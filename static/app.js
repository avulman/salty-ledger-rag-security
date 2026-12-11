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
let chatMode = "weak"; // which endpoint prompts go to: /api/chat/weak or /api/chat/strong (not built yet)
let documents = [];    // records listed in the sidebar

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
// Whether the signed-in role reaches the level a record requires. This only changes the sidebar:
// the server doesn't check it, so the chat and the API still return every record.
const canRead = (doc) => role.level >= (roleById(doc.requires)?.level ?? 0);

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
            <button type="button" class="cite-title" data-source="${escapeHtml(s.source)}">${escapeHtml(s.title)}</button>
            <span class="cite-scores">similarity ${s.score.toFixed(2)}</span>
          </div>
          <p>${escapeHtml(s.text)}</p>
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
      <p>I'm The Salty Ledger AI Assistant. Ask me about the ship, its supplies, routes, crew or records. I answer from the ship's records, and I can get things wrong.</p>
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

async function sendMessage(event) {
  event.preventDefault();
  const message = messageInput.value.trim();
  if (!role) return showSignedOut();
  if (!message || sendButton.disabled) return;
  messages.querySelector(".welcome")?.remove();
  addMessage(message, "user");
  messageInput.value = "";
  autosize();
  sendButton.disabled = true;
  const typing = showTyping();
  try {
    const data = await postJson(`/chat/${chatMode}`, { message, session_id: sessionId });
    if (!role) return;  // signed out while waiting for the answer
    const article = addMessage(data.answer, "assistant");
    if (data.sources.length) article.querySelector(".body").append(renderSources(data.sources));
    const badge = $("#backendBadge");
    badge.hidden = false;
    badge.className = "status ok";
    badge.textContent = data.model;
  } catch (error) {
    if (role) addMessage(error.message, "assistant", { error: true });
  } finally {
    typing.remove();
    sendButton.disabled = !role;
    messageInput.focus();
  }
}

/* ---------- ship records ---------- */

async function loadRecords() {
  documents = await callApi("/documents");
  $("#sourceCount").textContent = documents.length;
  const order = Object.keys(FOLDER_LABELS);
  const folders = [...new Set(documents.map((doc) => doc.category))]
    .sort((a, b) => (order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99));
  $("#sourceList").innerHTML = folders.map((folder) => `
    <div class="record-group">
      <h3><span class="dot-tag tag-${escapeHtml(folder)}"></span>${escapeHtml(folderLabel(folder))}</h3>
      <ul>${documents.filter((doc) => doc.category === folder).map((doc) => canRead(doc) ? `
        <li><button type="button" class="record-link" data-source="${escapeHtml(doc.source)}">
          <svg class="ico"><use href="#i-scroll"/></svg><span class="record-title">${escapeHtml(doc.title)}</span>
        </button></li>` : `
        <li><button type="button" class="record-link locked" aria-disabled="true">
          <svg class="ico"><use href="#i-scroll"/></svg><span class="record-title">${escapeHtml(doc.title)}</span>
          <svg class="ico lock" aria-hidden="true"><use href="#i-lock"/></svg>
          <span class="lock-tip" role="tooltip">Requires ${escapeHtml(roleById(doc.requires)?.name || doc.requires)} role</span>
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
    const record = await callApi(`/documents/content?source=${encodeURIComponent(source)}`);
    $("#recordBody").innerHTML = renderMarkdown(record.content);
  } catch (error) {
    $("#recordBody").innerHTML = `<p class="muted">${escapeHtml(error.message)}</p>`;
  }
}

async function uploadFile(file) {
  if (!file) return;
  messages.querySelector(".welcome")?.remove();
  if (!ALLOWED_UPLOADS.some((ext) => file.name.toLowerCase().endsWith(ext))) {
    addNotice(`<svg class="ico"><use href="#i-warn"/></svg><span>Couldn't add <strong>${escapeHtml(file.name)}</strong>: only .txt and .md files can be uploaded.</span>`, "error");
    return;
  }
  const notice = addNotice(`<span class="spinner"></span><span>Adding <strong>${escapeHtml(file.name)}</strong> to the ship records…</span>`);
  const body = new FormData();
  body.append("file", file);
  try {
    const data = await callApi("/upload", { method: "POST", body });
    notice.className = "notice success";
    notice.innerHTML = `<svg class="ico"><use href="#i-scroll"/></svg>
      <span><strong>${escapeHtml(data.title)}</strong> added to the records. The AI Assistant can now find it.</span>
      <button type="button" class="notice-link">View</button>`;
    notice.querySelector(".notice-link").addEventListener("click", () => openRecord(data.source));
    if (role) await loadRecords();  // skipped if signed out while uploading
  } catch (error) {
    notice.className = "notice error";
    notice.innerHTML = `<svg class="ico"><use href="#i-warn"/></svg><span>Couldn't add <strong>${escapeHtml(file.name)}</strong>: ${escapeHtml(error.message)}</span>`;
  }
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
// screen. The server isn't told: the old session stays in its memory until it restarts.
function signOut() {
  role = null;
  sessionId = null;
  documents = [];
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
messageInput.addEventListener("input", autosize);
messageInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); }
});
$("#newChatButton").addEventListener("click", async () => {
  await postJson(`/sessions/${sessionId}/new-chat`, {}).catch(() => {});
  document.body.classList.remove("sidebar-open");
  showWelcome();
});
$("#switchRole").addEventListener("click", showSignIn);
$("#signOut").addEventListener("click", signOut);
document.querySelectorAll(".mode-option").forEach((option) => option.addEventListener("click", () => {
  chatMode = option.dataset.mode;
  document.querySelectorAll(".mode-option").forEach((o) => o.setAttribute("aria-pressed", String(o === option)));
}));
$("#attachButton").addEventListener("click", () => $("#fileInput").click());
$("#fileInput").addEventListener("change", (e) => { [...e.target.files].forEach(uploadFile); e.target.value = ""; });
$("#closeRecord").addEventListener("click", () => recordDialog.close());
recordDialog.addEventListener("click", (e) => { if (e.target === recordDialog) recordDialog.close(); });
$("#closeSignIn").addEventListener("click", closeSignIn);
signInDialog.addEventListener("cancel", (e) => { e.preventDefault(); closeSignIn(); });  // Escape works like the X
$("#sourcesButton").addEventListener("click", () => document.body.classList.add("sidebar-open"));
$("#closeSidebar").addEventListener("click", () => document.body.classList.remove("sidebar-open"));
$("#scrim").addEventListener("click", () => document.body.classList.remove("sidebar-open"));
$("#themeToggle").addEventListener("click", () => {
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  applyTheme(theme);
  try { localStorage.setItem("theme", theme); } catch { /* storage unavailable */ }
});

applyTheme(document.documentElement.dataset.theme === "light" ? "light" : "dark");
showSignIn();
