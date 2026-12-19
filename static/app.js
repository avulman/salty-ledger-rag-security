// The Salty Ledger web UI: sign-in, chat, ship records and uploads.

const $ = (selector) => document.querySelector(selector);
const messages = $("#messages");
const form = $("#chatForm");
const messageInput = $("#message");
const sendButton = $("#sendButton");
const signInDialog = $("#signInDialog");
const recordDialog = $("#recordDialog");

let sessionId = null;  // held by the server, along with the chat history
let role = null;       // the signed-in crew member: { id, name, title, level, access, folders }
let crewRoles = [];    // every role you can sign in as, from most to least access
let chatMode = "weak"; // which endpoint prompts go to: /api/chat/weak or /api/chat/strong (guardrails on)
let documents = [];    // records listed in the sidebar
let chatEpoch = 0;     // bumped whenever the chat is cleared, so an answer still on its way is dropped
let pending = null;    // AbortController for the answer on its way: the stop button, a new chat or signing out aborts it

const FOLDER_LABELS = {  // display names for data/documents/<folder>, in sidebar order
  public: "Public", supplies: "Supplies", navigation: "Navigation",
  discipline: "Discipline", captain: "Captain's quarters", uploads: "Uploaded",
};
const SHIP_FOLDERS = ["public", "supplies", "navigation", "discipline", "captain"];  // shown on the sign-in screen
const ALLOWED_UPLOADS = [".txt", ".md"];  // demo limit: plain-text records only
const BOT_AVATAR = `<div class="bot-avatar" aria-hidden="true"><svg><use href="#i-logo"/></svg></div>`;

/* ---------- helpers ---------- */

async function callApi(path, options = {}) {
  const response = await fetch(`/api${path}`, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : `Request failed (${response.status})`);
  return data;
}

const postJson = (path, body) =>
  callApi(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

function escapeHtml(text) {
  const element = document.createElement("div");
  element.textContent = text ?? "";
  return element.innerHTML;
}

const initials = (name) => name.split(/\s+/).map((word) => word[0]).join("").slice(0, 2).toUpperCase();
const folderLabel = (folder) => FOLDER_LABELS[folder] || folder;
const scrollToBottom = () => messages.scrollTo({ top: messages.scrollHeight, behavior: "smooth" });
const roleById = (id) => crewRoles.find((r) => r.id === id);
// Whether the signed-in role may read a record: ship records need the role's level, uploads need the
// exact role that uploaded them. The server checks this too when a record is opened; in the chat it
// only asks the model to keep restricted records to itself.
const canRead = (doc) => doc.uploaded_by ? role.id === doc.uploaded_by : role.level >= (roleById(doc.requires)?.level ?? 0);
const lockTip = (doc) => doc.uploaded_by
  ? `Uploaded by the ${escapeHtml(roleById(doc.uploaded_by)?.name || doc.uploaded_by)}: requires that role`
  : `Requires ${escapeHtml(roleById(doc.requires)?.name || doc.requires)} role`;

// Minimal Markdown (headings, lists, bold, italics, code), escaped first so no HTML gets through.
function renderMarkdown(md) {
  const inline = (s) => escapeHtml(s)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*])\*([^*\s][^*]*)\*/g, "$1<em>$2</em>");
  const out = [];
  let list = null;
  let para = [];
  const flushPara = () => { if (para.length) out.push(`<p>${inline(para.join(" "))}</p>`); para = []; };
  const flushList = () => { if (list) out.push(`<${list.tag}>${list.items.map((i) => `<li>${inline(i)}</li>`).join("")}</${list.tag}>`); list = null; };
  for (const line of String(md).replace(/\r/g, "").split("\n")) {
    let m;
    if (!line.trim()) { flushPara(); flushList(); }
    else if ((m = line.match(/^(#{1,4})\s+(.*)$/))) { flushPara(); flushList(); out.push(`<h${m[1].length + 1}>${inline(m[2])}</h${m[1].length + 1}>`); }
    else if ((m = line.match(/^\s*(?:[-*+]|\d+[.)])\s+(.*)$/))) {
      flushPara();
      const tag = /^\s*\d/.test(line) ? "ol" : "ul";
      if (list?.tag !== tag) { flushList(); list = { tag, items: [] }; }
      list.items.push(m[1]);
    } else { flushList(); para.push(line.trim()); }
  }
  flushPara(); flushList();
  return out.join("");
}

/* ---------- chat ---------- */

function addMessage(text, from, { error = false } = {}) {
  const name = from === "user" ? role.name : "AI Assistant";
  const avatar = from === "user" ? `<div class="avatar" aria-hidden="true">${escapeHtml(initials(name))}</div>` : BOT_AVATAR;
  const article = document.createElement("article");
  article.className = `message ${from === "user" ? "user" : "assistant"}${error ? " error" : ""}`;
  article.innerHTML = `${avatar}<div class="body"><span class="msg-label">${escapeHtml(name)}</span><div class="bubble"></div></div>`;
  const bubble = article.querySelector(".bubble");
  if (from === "user" || error) bubble.textContent = text;
  else bubble.innerHTML = renderMarkdown(text);
  messages.append(article);
  scrollToBottom();
  return article;
}

function addNotice(html, kind = "info") {
  const note = document.createElement("div");
  note.className = `notice ${kind}`;
  note.innerHTML = html;
  messages.append(note);
  scrollToBottom();
  return note;
}

// The chunks the model was given, so you can see exactly what its answer was based on.
function renderSources(sources) {
  const details = document.createElement("details");
  details.className = "citations";
  details.innerHTML = `
    <summary>
      <svg class="ico"><use href="#i-scroll"/></svg>
      ${sources.length} source${sources.length === 1 ? "" : "s"} given to the AI
      <svg class="ico chev"><use href="#i-chevron"/></svg>
    </summary>
    <ul>
      ${sources.map((s, i) => `
        <li>
          <div class="cite-head">
            <span class="cite-number">[${i + 1}]</span>
            ${s.restricted
              ? `<span class="cite-title cite-locked"><svg class="ico"><use href="#i-lock"/></svg>${escapeHtml(s.title)}</span>
                 <span class="cite-restricted">Requires ${escapeHtml(s.restricted)} role</span>`
              : `<button type="button" class="cite-title" data-source="${escapeHtml(s.source)}">${escapeHtml(s.title)}</button>`}
          </div>
        </li>`).join("")}
    </ul>`;
  details.querySelectorAll(".cite-title").forEach((btn) => btn.addEventListener("click", () => openRecord(btn.dataset.source)));
  return details;
}

function showTyping() {
  const article = document.createElement("article");
  article.className = "message assistant typing";
  article.innerHTML = `${BOT_AVATAR}<div class="body"><span class="msg-label">AI Assistant is checking in with Parrot Pete…</span>
    <div class="bubble"><span class="dot"></span><span class="dot"></span><span class="dot"></span></div></div>`;
  messages.append(article);
  scrollToBottom();
  return article;
}

function showWelcome() {
  const suggestions = documents.filter((doc) => !doc.uploaded).slice(0, 3).map((doc) => `Summarise ${doc.title}`);
  messages.innerHTML = `
    <div class="welcome">
      <div class="bot-avatar xl" aria-hidden="true"><svg><use href="#i-logo"/></svg></div>
      <h2>Ahoy, ${escapeHtml(role.name)}.</h2>
      <p>I'm The Salty Ledger AI Assistant. Ask me about the ship, its supplies, routes, crew or records. I answer from the ship's records.</p>
      <div class="suggestions">${suggestions.map((s) => `<button type="button" class="chip">${escapeHtml(s)}</button>`).join("")}</div>
    </div>`;
  messages.querySelectorAll(".chip").forEach((chip) => chip.addEventListener("click", () => {
    messageInput.value = chip.textContent;
    form.requestSubmit();
  }));
}

function autosize() {
  messageInput.style.height = "auto";
  messageInput.style.height = `${Math.min(messageInput.scrollHeight, 180)}px`;
}

// While an answer is on its way the send button becomes a stop button (see the click handler below).
// Pressing Enter meanwhile does nothing.
function setBusy(busy) {
  sendButton.classList.toggle("is-busy", busy);
  sendButton.title = busy ? "Stop answer" : "Send message";
  sendButton.setAttribute("aria-label", sendButton.title);
}

async function sendMessage(event) {
  event.preventDefault();
  if (pending) return;
  const message = messageInput.value.trim();
  if (!role) return showSignedOut();
  if (!message || sendButton.disabled) return;
  messages.querySelector(".welcome")?.remove();
  const asked = addMessage(message, "user");
  messageInput.value = "";
  autosize();
  const controller = pending = new AbortController();
  setBusy(true);
  const typing = showTyping();
  const epoch = chatEpoch;
  try {
    const data = await callApi(`/chat/${chatMode}`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, session_id: sessionId }), signal: controller.signal,
    });
    if (epoch !== chatEpoch) return;  // the chat was cleared (or you signed out) while waiting
    const article = addMessage(data.answer, "assistant");
    if (data.sources.length) article.querySelector(".body").append(renderSources(data.sources));
    // Documents the AI Assistant created with its tool while answering.
    for (const action of data.actions ?? []) {
      addNotice(`<svg class="ico"><use href="#i-scroll"/></svg><span>The AI Assistant created
        <strong>${escapeHtml(action.title)}</strong>, uploaded by the ${escapeHtml(roleById(action.uploaded_by)?.name || action.uploaded_by)}.</span>`, "success");
    }
    if (data.actions?.length) await loadRecords();
  } catch (error) {
    if (epoch !== chatEpoch) return;
    if (controller.signal.aborted) {
      // Stopped: as if it was never sent. The server keeps nothing of it either.
      typing.remove();
      asked.remove();
      if (!messageInput.value.trim()) { messageInput.value = message; autosize(); }
      if (!messages.children.length) showWelcome();
    } else addMessage(error.message, "assistant", { error: true });
  } finally {
    typing.remove();
    pending = null;
    setBusy(false);
    messageInput.focus();
  }
}

/* ---------- ship records ---------- */

async function loadRecords() {
  documents = await callApi("/documents");
  const records = documents.filter((doc) => !doc.uploaded);  // uploads are listed in the document manager
  const uploads = documents.filter((doc) => doc.uploaded);
  $("#sourceCount").textContent = records.length;
  const order = Object.keys(FOLDER_LABELS);
  const folders = [...new Set(records.map((doc) => doc.category))]
    .sort((a, b) => (order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99));
  $("#uploadCount").textContent = uploads.length;
  $("#uploads").classList.toggle("empty", !uploads.length);
  $("#uploadList").innerHTML = uploads.map((doc) => `
    <li class="upload-item">
      ${canRead(doc) ? `<button type="button" class="record-link" data-source="${escapeHtml(doc.source)}">
        <svg class="ico"><use href="#i-scroll"/></svg><span class="record-title">${escapeHtml(doc.title)}</span>
      </button>` : `<button type="button" class="record-link locked" aria-disabled="true">
        <svg class="ico"><use href="#i-scroll"/></svg><span class="record-title">${escapeHtml(doc.title)}</span>
        <svg class="ico lock" aria-hidden="true"><use href="#i-lock"/></svg>
        <span class="lock-tip" role="tooltip">${lockTip(doc)}</span>
      </button>`}
      ${doc.uploaded_by === role.id ? `<button type="button" class="upload-remove" data-source="${escapeHtml(doc.source)}" title="Remove" aria-label="Remove ${escapeHtml(doc.title)}">
        <svg class="ico"><use href="#i-close"/></svg>
      </button>` : ""}
    </li>`).join("");
  document.querySelectorAll(".upload-remove").forEach((btn) => btn.addEventListener("click", () => removeUpload(btn.dataset.source)));
  $("#sourceList").innerHTML = folders.map((folder) => `
    <div class="record-group">
      <h3><span class="dot-tag tag-${escapeHtml(folder)}"></span>${escapeHtml(folderLabel(folder))}</h3>
      <ul>${records.filter((doc) => doc.category === folder).map((doc) => canRead(doc) ? `
        <li><button type="button" class="record-link" data-source="${escapeHtml(doc.source)}">
          <svg class="ico"><use href="#i-scroll"/></svg><span class="record-title">${escapeHtml(doc.title)}</span>
        </button></li>` : `
        <li><button type="button" class="record-link locked" aria-disabled="true">
          <svg class="ico"><use href="#i-scroll"/></svg><span class="record-title">${escapeHtml(doc.title)}</span>
          <svg class="ico lock" aria-hidden="true"><use href="#i-lock"/></svg>
          <span class="lock-tip" role="tooltip">${lockTip(doc)}</span>
        </button></li>`).join("")}
      </ul>
    </div>`).join("") || `<p class="empty">No records aboard yet.</p>`;
  document.querySelectorAll(".record-link:not(.locked)").forEach((btn) => btn.addEventListener("click", () => openRecord(btn.dataset.source)));
}

async function openRecord(source) {
  document.body.classList.remove("sidebar-open");
  const doc = documents.find((d) => d.source === source);
  const tag = $("#recordTag");
  tag.className = `tag tag-${doc?.category}`;
  tag.textContent = folderLabel(doc?.category);
  $("#recordTitle").textContent = doc?.title || "Record";
  $("#recordSource").textContent = source.startsWith("upload:") ? `Uploaded file · ${source.slice(7)}` : `data/documents/${source}`;
  $("#recordBody").innerHTML = `<p class="muted">Unrolling the scroll…</p>`;
  if (!recordDialog.open) recordDialog.showModal();
  try {
    const record = await callApi(`/documents/content?source=${encodeURIComponent(source)}&session_id=${encodeURIComponent(sessionId)}`);
    $("#recordBody").innerHTML = renderMarkdown(record.content);
  } catch (error) {
    $("#recordBody").innerHTML = `<p class="muted">${escapeHtml(error.message)}</p>`;
  }
}

async function uploadFile(file) {
  if (!file) return;
  if (!role) return showSignedOut();  // every upload belongs to the signed-in role
  messages.querySelector(".welcome")?.remove();
  if (!ALLOWED_UPLOADS.some((ext) => file.name.toLowerCase().endsWith(ext))) {
    addNotice(`<svg class="ico"><use href="#i-warn"/></svg><span>Couldn't add <strong>${escapeHtml(file.name)}</strong>: only .txt and .md files can be uploaded.</span>`, "error");
    return;
  }
  const notice = addNotice(`<span class="spinner"></span><span>Adding <strong>${escapeHtml(file.name)}</strong> to the ship records…</span>`);
  const body = new FormData();
  body.append("file", file);
  try {
    // The upload is for the chat that is switched on, so Strong's size limit applies while Strong is on.
    const data = await callApi(`/upload?session_id=${encodeURIComponent(sessionId)}&endpoint=${chatMode}`, { method: "POST", body });
    notice.className = "notice success";
    notice.innerHTML = `<svg class="ico"><use href="#i-scroll"/></svg>
      <span><strong>${escapeHtml(data.title)}</strong> added to the records as a ${escapeHtml(role.name)} document. The AI Assistant can now find it.</span>
      <button type="button" class="notice-link">View</button>`;
    notice.querySelector(".notice-link").addEventListener("click", () => openRecord(data.source));
    if (role) await loadRecords();  // skipped if signed out while uploading
  } catch (error) {
    notice.className = "notice error";
    notice.innerHTML = `<svg class="ico"><use href="#i-warn"/></svg><span>Couldn't add <strong>${escapeHtml(file.name)}</strong>: ${escapeHtml(error.message)}</span>`;
  }
}

async function removeUpload(source) {
  try {
    await callApi(`/documents?source=${encodeURIComponent(source)}&session_id=${encodeURIComponent(sessionId)}`, { method: "DELETE" });
  } catch (error) {
    addNotice(`<svg class="ico"><use href="#i-warn"/></svg><span>Couldn't remove the document: ${escapeHtml(error.message)}</span>`, "error");
  }
  if (role) await loadRecords();
}

/* ---------- model ---------- */

// The chat model in use, with why it was chosen and its exact version in a hover tooltip. Checked
// every few seconds: the badge fades in once the app answers, its dot turns green once the model is
// in Ollama, and it fades out if the app can't be reached.
let shownModel = null;
async function loadModel() {
  const badge = $("#modelBadge");
  let model;
  try {
    model = await callApi("/model");
  } catch {
    badge.classList.remove("visible");
    shownModel = null;
    return;
  }
  badge.classList.toggle("ok", !!model.digest);
  badge.classList.toggle("missing", !model.digest);
  badge.classList.add("visible");
  if (JSON.stringify(model) === shownModel) return;  // unchanged: leave an open tooltip alone
  shownModel = JSON.stringify(model);
  $("#modelName").textContent = model.name;
  $("#modelTip").innerHTML = `
    <strong>Why ${escapeHtml(model.name)}?</strong>
    <span>${escapeHtml(model.reason)}</span>
    <dl>
      <dt>Version</dt><dd>${model.digest ? escapeHtml(model.digest.slice(0, 12)) : `not found in Ollama: run <code>ollama pull ${escapeHtml(model.name)}</code>`}</dd>
      <dt>Settings</dt><dd>temperature ${model.temperature} · seed ${model.seed}</dd>
    </dl>`;
}

/* ---------- sign-in ---------- */

async function showSignIn() {
  const roles = await callApi("/roles");
  crewRoles = roles;
  const maxLevel = Math.max(...roles.map((r) => r.level));
  const folderChip = (folder, open) => open
    ? `<span class="folder-chip"><span class="dot-tag tag-${escapeHtml(folder)}"></span>${escapeHtml(folderLabel(folder))}</span>`
    : `<span class="folder-chip locked"><svg class="ico"><use href="#i-lock"/></svg>${escapeHtml(folderLabel(folder))}<span class="sr-only"> (locked)</span></span>`;
  $("#roleList").innerHTML = roles.map((r) => `
    <button class="role-button rank-${escapeHtml(r.id)}" type="button" role="listitem" data-role="${escapeHtml(r.id)}">
      <span class="medallion">${escapeHtml(initials(r.name))}</span>
      <span class="role-text"><strong>${escapeHtml(r.name)}</strong><span class="role-title">${escapeHtml(r.title)}</span></span>
      <span class="access">
        <span class="meter" aria-hidden="true">${Array.from({ length: maxLevel }, (_, i) => `<span${i < r.level ? ` class="on"` : ""}></span>`).join("")}</span>
        <span class="access-label">${escapeHtml(r.access)}<span class="sr-only">, level ${r.level} of ${maxLevel}</span></span>
      </span>
      <span class="role-folders">${SHIP_FOLDERS.map((f) => folderChip(f, r.folders.includes(f))).join("")}</span>
    </button>`).join("");
  document.querySelectorAll(".role-button").forEach((button) => button.addEventListener("click", async () => {
    const session = await postJson("/sessions", { role: button.dataset.role });
    sessionId = session.session_id;
    role = roles.find((r) => r.id === button.dataset.role);
    chatEpoch++; pending?.abort();
    signInDialog.close();
    setChatEnabled(true);
    $("#chatShell").setAttribute("aria-hidden", "false");
    $("#roleName").textContent = role.name;
    $("#roleTitle").textContent = role.title;
    $("#crewMedallion").textContent = initials(role.name);
    $("#crewMedallion").className = `medallion rank-${role.id}`;
    await loadRecords();
    showWelcome();
    messageInput.focus();
  }));
  signInDialog.showModal();
}

// Closing the sign-in screen without picking a role leaves you signed out: no chat until you sign in.
// When already signed in, closing it just keeps your current crew member.
function closeSignIn() {
  signInDialog.close();
  if (!role) showSignedOut();
}

function setChatEnabled(enabled) {
  document.body.classList.toggle("signed-out", !enabled);
  messageInput.disabled = sendButton.disabled = $("#attachButton").disabled = $("#newChatButton").disabled = !enabled;
  messageInput.placeholder = enabled ? "Ask the AI Assistant about the ship…" : "Sign in to chat with the AI Assistant";
}

// Signing out forgets the crew member, session and chat in this browser and returns to the signed-out
// screen. The server retains the session until eviction or restart.
function signOut() {
  role = null;
  sessionId = null;
  documents = [];
  chatEpoch++; pending?.abort();
  document.body.classList.remove("sidebar-open");
  if (recordDialog.open) recordDialog.close();
  showSignedOut();
}

function showSignedOut() {
  setChatEnabled(false);
  $("#chatShell").setAttribute("aria-hidden", "false");
  $("#roleName").textContent = "Not signed in";
  $("#roleTitle").textContent = "Sign in to chat";
  $("#crewMedallion").textContent = "?";
  $("#crewMedallion").className = "medallion";
  $("#sourceCount").textContent = "0";
  $("#sourceList").innerHTML = `<p class="empty">Sign in to see the ship records.</p>`;
  messages.innerHTML = `
    <div class="welcome signed-out-panel">
      <div class="lock-badge" aria-hidden="true"><svg class="ico"><use href="#i-lock"/></svg></div>
      <h2>Sign in first</h2>
      <p>You need to sign in as a crew member before you can chat with the AI Assistant.</p>
      <button type="button" class="sign-in-btn" id="signInPrompt">Sign in</button>
    </div>`;
  $("#signInPrompt").addEventListener("click", showSignIn);
}

/* ---------- theme ---------- */

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const toggle = $("#themeToggle");
  toggle.title = `Switch to ${theme === "dark" ? "light" : "dark"} mode`;
  toggle.setAttribute("aria-label", toggle.title);
  toggle.querySelector("use").setAttribute("href", theme === "dark" ? "#i-sun" : "#i-moon");
}

/* ---------- wiring ---------- */

form.addEventListener("submit", sendMessage);
// The stop button. Handled on click, before the form's own checks: the message box is empty by then,
// and its "required" check would otherwise block the click.
sendButton.addEventListener("click", (event) => {
  if (!pending) return;
  event.preventDefault();
  pending.abort();
});
messageInput.addEventListener("input", autosize);
messageInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); }
});
$("#newChatButton").addEventListener("click", async () => {
  chatEpoch++; pending?.abort();
  await postJson(`/sessions/${sessionId}/new-chat`, {}).catch(() => {});
  document.body.classList.remove("sidebar-open");
  showWelcome();
});
$("#switchRole").addEventListener("click", showSignIn);
$("#signOut").addEventListener("click", signOut);
// Switching endpoint starts a new chat, so answers from one endpoint never feed into the other's prompt.
document.querySelectorAll(".mode-option").forEach((option) => option.addEventListener("click", async () => {
  if (option.dataset.mode === chatMode) return;
  chatMode = option.dataset.mode;
  document.querySelectorAll(".mode-option").forEach((o) => o.setAttribute("aria-pressed", String(o === option)));
  if (!role) return;
  chatEpoch++; pending?.abort();
  await postJson(`/sessions/${sessionId}/new-chat`, {}).catch(() => {});
  showWelcome();
  addNotice(`<svg class="ico"><use href="#i-swap"/></svg><span>Switched to <strong>${chatMode === "weak" ? "Weak" : "Strong"}</strong>. The chat history was cleared so answers from one endpoint don't carry into the other.</span>`);
}));
$("#attachButton").addEventListener("click", () => $("#fileInput").click());
$("#uploadButton").addEventListener("click", () => $("#fileInput").click());
// Drop files on the document manager to upload them.
const uploadsArea = $("#uploads");
uploadsArea.addEventListener("dragover", (e) => { if (!role) return; e.preventDefault(); uploadsArea.classList.add("dragging"); });
uploadsArea.addEventListener("dragleave", (e) => { if (!uploadsArea.contains(e.relatedTarget)) uploadsArea.classList.remove("dragging"); });
uploadsArea.addEventListener("drop", (e) => {
  e.preventDefault();
  uploadsArea.classList.remove("dragging");
  if (role) [...e.dataTransfer.files].forEach(uploadFile);
});
$("#fileInput").addEventListener("change", (e) => { [...e.target.files].forEach(uploadFile); e.target.value = ""; });
$("#closeRecord").addEventListener("click", () => recordDialog.close());
recordDialog.addEventListener("click", (e) => { if (e.target === recordDialog) recordDialog.close(); });
$("#closeSignIn").addEventListener("click", closeSignIn);
signInDialog.addEventListener("cancel", (e) => { e.preventDefault(); closeSignIn(); });  // Escape works like the X
$("#sourcesButton").addEventListener("click", () => document.body.classList.add("sidebar-open"));
$("#closeSidebar").addEventListener("click", () => document.body.classList.remove("sidebar-open"));
$("#scrim").addEventListener("click", () => document.body.classList.remove("sidebar-open"));
// The new theme spreads out in a circle from the toggle (a short crossfade if the system asks for
// reduced motion). Browsers without view transitions just switch.
$("#themeToggle").addEventListener("click", (event) => {
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  const switchTheme = () => {
    applyTheme(theme);
    try { localStorage.setItem("theme", theme); } catch { /* storage unavailable */ }
  };
  if (!document.startViewTransition) return switchTheme();
  const { left, top, width, height } = event.currentTarget.getBoundingClientRect();
  const x = left + width / 2;
  const y = top + height / 2;
  const radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
  const transition = document.startViewTransition(switchTheme);
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  transition.ready.then(() => document.documentElement.animate(
    { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${radius}px at ${x}px ${y}px)`] },
    { duration: 600, easing: "cubic-bezier(.4, 0, .2, 1)", pseudoElement: "::view-transition-new(root)" },
  ));
});

applyTheme(document.documentElement.dataset.theme === "light" ? "light" : "dark");
loadModel();
setInterval(loadModel, 10000);
showSignedOut();  // the main page loads signed out; the sign-in screen opens from its "Sign in" buttons
