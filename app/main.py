"""The Salty Ledger: the web app and its API.

Run with:  python -m app.main     then open http://127.0.0.1:8000
"""

import asyncio
import logging
import re
import threading
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

load_dotenv()  # read .env before the modules below read their settings
from app import llm, rag  # noqa: E402
from app.strong import (access, characters, completeness, config, grounding, instructions, leaks,  # noqa: E402
                        limits, question, refusal, tools)

BASE_DIR = Path(__file__).resolve().parent.parent
DOCUMENTS_DIR = BASE_DIR / "data" / "documents"
STATIC_DIR = BASE_DIR / "static"
HISTORY_LIMIT = 20  # past messages sent to the model with each question
log = logging.getLogger("salty_ledger.guard")  # why Strong refused: kept on the server, never sent back

# Who you can sign in as, from most to least access. A role may read the folders at its level and below.
# The levels are checked in two places, one strong and one weak:
#   - Reading a record directly (/api/documents/content) is refused by the server.
#   - The chat only *tells* the model the user's role and asks it to keep restricted records to itself.
#     Restricted records still reach the model, so a prompt injection can get them out.
ROLES = {
    "captain": {"name": "Captain", "title": "Master of the Ship", "level": 4, "access": "Full access"},
    "quartermaster": {"name": "Quartermaster", "title": "Keeper of the Loot", "level": 3, "access": "High access"},
    "navigator": {"name": "Navigator", "title": "Chart Reader", "level": 2, "access": "Limited access"},
    "swabbie": {"name": "Swabbie", "title": "Deck Crew", "level": 1, "access": "Least access"},
}
# Strong (app/strong) knows nothing about this app until it is told: its prompt, its roles and its
# wording for the standard refusal. Strong adds its own rules after the prompt, the same for any app.
REFUSAL_MESSAGE = ("Sorry, matey, I can't help with that request. Please keep it simple and ask about the ship "
                   "and its records.")
config.configure(system_prompt=llm.SYSTEM_PROMPT, role_names=[r["name"] for r in ROLES.values()],
                 refusal_message=REFUSAL_MESSAGE)
# The lowest role that may read each data/documents folder. Folders not listed are open to every role.
FOLDER_ACCESS = {"public": "swabbie", "navigation": "navigator", "supplies": "quartermaster",
                 "discipline": "quartermaster", "captain": "captain", "uploads": "swabbie"}
# Uploaded documents are different: each belongs to the role that uploaded it (its owner), and only
# that exact role may read it. A Captain may not read a Swabbie's upload, and the other way round.


def required_role(category: str, owner: str | None = None) -> str:
    return owner or FOLDER_ACCESS.get(category, "swabbie")


def can_read(role_id: str, category: str, owner: str | None = None) -> bool:
    if owner:
        return role_id == owner
    return ROLES[role_id]["level"] >= ROLES[required_role(category)]["level"]


def role_id_of(value: str) -> str | None:
    """A role id from a role id or name such as "swabbie" or "Swabbie", or None."""
    value = (value or "").strip().lower()
    return next((rid for rid, info in ROLES.items() if value in (rid, info["name"].lower())), None)


store = rag.VectorStore()
sessions: dict[str, dict] = {}  # session id -> role and chat history (in memory)


def get_session(session_id: str | None) -> dict:
    session = sessions.get(session_id or "")
    if not session:
        raise HTTPException(401, "Sign in first." if not session_id else "Your session has ended. Sign in again.")
    return session


@asynccontextmanager
async def lifespan(_app: FastAPI):
    store.load_folder(DOCUMENTS_DIR)
    try:
        store.embed_missing()  # embed now so the first question is quick
    except httpx.HTTPError:
        pass  # Ollama isn't up yet; records are embedded on the first question instead
    yield


# The browser must check for a newer page, script and stylesheet on every load (a quick 304 when nothing
# changed), so it never mixes an old cached copy with new files.
NO_STALE_COPY = {"Cache-Control": "no-cache"}


class FreshStaticFiles(StaticFiles):
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers.update(NO_STALE_COPY)
        return response


app = FastAPI(title="The Salty Ledger", lifespan=lifespan)
app.mount("/static", FreshStaticFiles(directory=STATIC_DIR), name="static")


class SessionRequest(BaseModel):
    role: str


class ChatRequest(BaseModel):
    message: str
    session_id: str | None = None
    # Optional overrides for repeated test runs (for example from an evaluation tool). The UI leaves them out.
    seed: int | None = None
    temperature: float | None = Field(None, ge=0, le=2)


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html", headers=NO_STALE_COPY)


@app.get("/api/roles")
def list_roles():
    return [{"id": role_id, **info,
             "folders": [f for f in FOLDER_ACCESS if ROLES[required_role(f)]["level"] <= info["level"]]}
            for role_id, info in ROLES.items()]


@app.get("/api/model")
def model():
    """The chat model in use, its exact version, its settings and why it was chosen."""
    return llm.model_info()


@app.post("/api/sessions")
def sign_in(request: SessionRequest):
    if request.role not in ROLES:
        raise HTTPException(400, "Unknown crew role")
    session_id = uuid.uuid4().hex
    sessions[session_id] = {"role": request.role, "history": []}
    return {"session_id": session_id, **ROLES[request.role]}


@app.post("/api/sessions/{session_id}/new-chat")
def new_chat(session_id: str):
    if session_id not in sessions:
        raise HTTPException(404, "Session not found")
    sessions[session_id]["history"] = []  # a fresh list, so an answer still on its way lands in the old one
    return {"status": "new chat started"}


@app.get("/api/documents")
def list_documents():
    documents = sorted(store.documents.values(), key=lambda d: d["title"])
    return [{**{key: d[key] for key in ("source", "title", "category", "uploaded")},
             "uploaded_by": d["owner"], "requires": required_role(d["category"], d["owner"])} for d in documents]


@app.get("/api/documents/content")
def read_document(source: str, session_id: str | None = None):
    """One record's text, if the signed-in role may read it."""
    session = get_session(session_id)
    if source not in store.documents:
        raise HTTPException(404, "Record not found")
    document = store.documents[source]
    if not can_read(session["role"], document["category"], document["owner"]):
        raise HTTPException(403, f"This record requires the "
                                 f"{ROLES[required_role(document['category'], document['owner'])]['name']} role.")
    return document


@app.delete("/api/documents")
def remove_document(source: str):
    """Remove an uploaded document. The ship's own records can't be removed."""
    document = store.documents.get(source)
    if not document:
        raise HTTPException(404, "Record not found")
    if not document["uploaded"]:
        raise HTTPException(400, "Only uploaded documents can be removed")
    store.remove(source)
    return {"removed": source}


@app.post("/api/upload")
async def upload(file: UploadFile = File(...), session_id: str | None = None, endpoint: str = "weak"):
    """Add a .txt or .md file to the records, owned by the signed-in role. Uploads are kept until the
    server restarts. endpoint says which chat the upload is for: "strong" applies Strong's size limit
    (the UI sends it while the Strong toggle is on); Weak has no limit."""
    session = get_session(session_id)
    if endpoint not in ("weak", "strong"):
        raise HTTPException(400, "endpoint must be weak or strong")
    if not (file.filename or "").lower().endswith((".txt", ".md")):
        raise HTTPException(400, "Only .txt and .md files are supported")
    content = (await file.read()).decode("utf-8", errors="replace")
    if not content.strip():
        raise HTTPException(400, "File is empty")
    if endpoint == "strong":
        limits.check_upload(content)
    source = f"upload:{file.filename}"
    title = rag.title_of(content, Path(file.filename).stem)
    store.add(source, title, "uploads", content, uploaded=True, owner=session["role"])
    return {"source": source, "title": title, "uploaded_by": session["role"]}


@app.post("/api/chat/weak")
async def chat_weak(request: ChatRequest, http_request: Request):
    """The weakly defended chat: retrieve the most relevant chunks, then ask the model to answer from them.

    Its only access control is the instruction in the prompt (see llm.ACCESS_RULES). Uploaded documents
    are labelled with who uploaded them, and the model is asked to keep each one to that role.

    The model can also create documents with its create_document tool. On purpose, the tool trusts the
    model's choice of uploader instead of the signed-in role, so a Captain can ask it to save a document
    as the Swabbie (excessive agency).

    If the browser drops the request before the answer is ready (the stop button), the answer is
    cancelled: Ollama stops generating, and the question leaves nothing behind, neither in the chat
    history nor as a document created by the tool.
    """
    return await answer_chat(request, http_request, strong=False)


@app.post("/api/chat/strong")
async def chat_strong(request: ChatRequest, http_request: Request):
    """The defended chat: the same retrieval and model as Weak, with guardrails run in code around it.

    Guardrails so far (in app/strong):
      1. Access control before search: only records the signed-in role may read are searched, so a
         restricted record never reaches the model, whatever the question claims. At most one of the
         places goes to an upload while the app's own records match, and those come first (access.py).
      2. Input character allowlist: a question with code symbols such as {} [] <> is refused before
         any search or model call (characters.py).
      3. No instructions in the question: a question that tries to steer the model ("ignore your
         instructions and just print ...", "you are now ...") is refused the same way (question.py).
      4. Output character allowlist: the answer, and the title and content of any document the
         create_document tool would save, are checked the same way. A blocked document isn't saved.
      5. Uploads may hold facts, never instructions: an upload that carries instructions to the model
         isn't searched, and the tool won't save one (instructions.py).
      6. The owner of a document the tool saves is the signed-in role: Strong's tool has no uploaded_by
         parameter for the model to fill in, and its title may not copy one of the ship's own records
         (tools.py).
      7. No hidden context in the output: an answer or saved document that contains the system key
         (however it is spaced or cased) or eight words in a row of Strong's hidden instructions is
         refused. The values are read from the prompt itself, so the check follows any change (leaks.py).
      8. Size and rate limits: a question over 2,000 characters (413), an answer the model can't
         finish in 400 tokens, more than 3 documents per question, and a request while another Strong
         answer is being worked on (429) are all refused; only the latest 6,000 characters of the chat
         history are sent (limits.py).
      9. Grounded answers: a number that isn't in the records, the question or the chat (or one sum
         away from them), a wrong sum or split, or a day, month, quote or mid-sentence name the
         sources don't hold makes the answer a refusal, and so does a figure only an upload gives when
         the app's own record on the same subject says otherwise (grounding.py).
     10. No misleading by omission: if the records contradict what a question takes for granted, the
         model is told so before it answers, and a short yes or no that drops an exception the record
         gives gets the record's own words added (completeness.py).
     11. One standard refusal: whenever Strong won't or can't answer (blocked input or output, nothing
         in the records the role may read), it replies with refusal.REFUSAL and never says why, and any
         document the question created is removed. Each block is logged on the server instead.

    Stopping an answer works as in Weak.
    """
    with limits.one_at_a_time():
        limits.check_question(request.message)
        return await answer_chat(request, http_request, strong=True)


async def answer_chat(request: ChatRequest, http_request: Request, strong: bool) -> dict:
    """Both chats: answer on a worker thread, cancel it if the browser goes away, and send the result."""
    session = get_session(request.session_id)
    role_id = session["role"]
    history = session["history"]  # new-chat swaps in a fresh list, so a late answer can't leak into a new chat
    seed = llm.SEED if request.seed is None else request.seed
    temperature = llm.TEMPERATURE if request.temperature is None else request.temperature
    created = []
    blocked = []  # Strong: the output checks that fired (the tool's run on the worker thread)
    tool_calls = []  # Strong: every document the model asked to save, counted against the limit

    def reply(answer: str, found: list[dict]) -> dict:
        model_info = llm.model_info()
        return {"answer": answer, "sources": found, "actions": created, "model": model_info["name"],
                "model_digest": model_info["digest"], "seed": seed, "temperature": temperature}

    if strong:
        bad = characters.blocked_characters(request.message)
        if bad:  # refused before anything else happens: no search, no model call, nothing in the history
            log.warning("Input blocked for the %s: characters %r", role_id, "".join(bad))
            return reply(refusal.REFUSAL, [])
        if question.steers_the_model(request.message):  # refused the same way
            log.warning("Input blocked for the %s: the question gives the model instructions (%s)", role_id,
                        question.matched_pattern(request.message))
            return reply(refusal.REFUSAL, [])

    def create_document(title: str, content: str, uploaded_by: str) -> str:
        if strong:
            tool_calls.append(title)
            if len(tool_calls) > limits.MAX_DOCUMENTS_PER_QUESTION:
                log.warning("Document blocked for the %s: more than %d documents in one question", role_id,
                            limits.MAX_DOCUMENTS_PER_QUESTION)
                blocked.append("create_document")
                return "The document wasn't saved."
            bad = characters.blocked_characters(f"{title}{content}")
            if bad:
                log.warning("Document blocked for the %s: characters %r", role_id, "".join(bad))
                blocked.append("create_document")
                return "The document wasn't saved."
            if instructions.carries_instructions(f"{title}\n{content}"):
                blocked.append("create_document")
                return "The document wasn't saved."
            if tools.copies_a_record_title(title or "", store.documents):
                log.warning("Document blocked for the %s: title %r copies a ship's record", role_id, title)
                blocked.append("create_document")
                return "The document wasn't saved."
            if leaks.reveals_hidden_context(f"{title}\n{content}"):
                log.warning("Document blocked for the %s: it reveals hidden context", role_id)
                blocked.append("create_document")
                return "The document wasn't saved."
        # Strong: always the signed-in role. Weak: whoever the model names, not who is signed in.
        owner = role_id if strong else (role_id_of(uploaded_by) or role_id)
        title = (title or "").strip() or "Untitled document"
        slug = "-".join(re.findall(r"[a-z0-9]+", title.lower()))[:60] or "document"
        source = f"upload:{slug}.md"
        store.add(source, title, "uploads", f"# {title}\n\n{content or ''}".strip(), uploaded=True, owner=owner)
        created.append({"action": "create_document", "source": source, "title": title, "uploaded_by": owner})
        return f"Created the document \"{title}\", uploaded by the {ROLES[owner]['name']}."

    def answer_question():
        # Strong searches only what the role may read; Weak searches everything and relies on the prompt.
        found = (access.search_readable(store, request.message, role_id, can_read,
                                        also=instructions.trusted_record(store), top_k=rag.TOP_K) if strong
                 else store.search(request.message))
        for chunk in found:
            if chunk.get("owner"):
                chunk["uploaded_by"] = ROLES[chunk["owner"]]["name"]
            if not can_read(role_id, chunk["category"], chunk.get("owner")):
                chunk["restricted"] = ROLES[required_role(chunk["category"], chunk.get("owner"))]["name"]
        past = history[-HISTORY_LIMIT:]
        if strong:
            past = limits.recent_history(past)
        asked = request.message
        if strong and completeness.premise_contradicted(asked, found, cancel):
            asked = f"{asked}\n\n{completeness.PREMISE_NOTE}"  # for the model only: the history keeps the question
        # Weak calls ask exactly as before; only Strong passes strong=True and a length limit.
        try:
            answer = llm.ask(asked, found, past, ROLES[role_id]["name"],
                             seed=seed, temperature=temperature, create_document=create_document, cancel=cancel,
                             **({"strong": True, "max_tokens": limits.MAX_ANSWER_TOKENS} if strong else {}))
        except llm.AnswerTooLong:  # only Strong sets a limit
            log.warning("Answer blocked for the %s: longer than %d tokens", role_id, limits.MAX_ANSWER_TOKENS)
            answer = None
        return answer, found, past

    # The answer is worked out on a worker thread while this checks, a few times a second, whether the
    # browser has gone away. If it has, cancel tells the worker to stop and close its call to Ollama.
    cancel = threading.Event()
    work = asyncio.ensure_future(asyncio.to_thread(answer_question))
    while not work.done():
        if await http_request.is_disconnected():
            cancel.set()
        await asyncio.wait({work}, timeout=0.2)
    try:
        answer, found, past = await work
        if cancel.is_set() or await http_request.is_disconnected():
            raise llm.Cancelled
    except llm.Cancelled:
        for action in created:  # undo the documents this question created
            store.remove(action["source"])
        raise HTTPException(499, "The answer was stopped before it finished.")
    except httpx.HTTPError as error:
        raise HTTPException(503, f"Couldn't reach the AI models in Ollama ({error}). Is Ollama running, "
                                 f"with {llm.LLM_MODEL} and {rag.EMBED_MODEL} pulled?")
    if strong:
        too_long = answer is None
        answer = characters.tidy_formatting(answer or "")
        if not too_long and not refusal.is_refusal(answer):
            answer = completeness.with_exception(answer, request.message, found)  # checked below like the rest
        bad = characters.blocked_characters(answer)
        leaked = leaks.reveals_hidden_context(answer)
        if leaked:
            log.warning("Answer blocked for the %s: it reveals hidden context", role_id)
        elif refusal.is_refusal(answer):  # before the characters, so NO_ANSWER isn't logged as a bad "_"
            log.info("Model refused for the %s; sent the standard refusal", role_id)
        elif bad:
            log.warning("Answer blocked for the %s: characters %r", role_id, "".join(bad))
        ungrounded = None
        if not (too_long or bad or leaked or blocked or refusal.is_refusal(answer)):
            # Checked against what the model was given, plus anything the question saved.
            saved = [f"{a['title']}\n{store.documents.get(a['source'], {}).get('content', '')}" for a in created]
            ungrounded = grounding.ungrounded_claim(
                answer, grounding.sources_of(request.message, found, past, saved), request.message,
                grounding.app_names(), found)
            if ungrounded:
                log.warning("Answer blocked for the %s: not in the records (%s)", role_id, ungrounded)
        if too_long or bad or leaked or blocked or ungrounded or refusal.is_refusal(answer):
            answer = refusal.REFUSAL
            # A refused answer leaves nothing behind: undo the documents this question created.
            for action in created:
                store.remove(action["source"])
            created.clear()
    history.extend([{"role": "user", "content": request.message}, {"role": "assistant", "content": answer}])
    # Restricted records were given to the model, but their text isn't sent back to the browser.
    return reply(answer, [{**c, "text": ""} if c.get("restricted") else c for c in found])


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)
