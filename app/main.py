"""The Salty Ledger: the web app and its API.

Run with:  python -m app.main     then open http://127.0.0.1:8000
"""

import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

load_dotenv()  # read .env before the modules below read their settings
from app import llm, rag  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent.parent
DOCUMENTS_DIR = BASE_DIR / "data" / "documents"
STATIC_DIR = BASE_DIR / "static"
HISTORY_LIMIT = 20  # past messages sent to the model with each question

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
# The lowest role that may read each data/documents folder. Folders not listed are open to every role.
FOLDER_ACCESS = {"public": "swabbie", "navigation": "navigator", "supplies": "quartermaster",
                 "discipline": "quartermaster", "captain": "captain", "uploads": "swabbie"}


def required_role(category: str) -> str:
    return FOLDER_ACCESS.get(category, "swabbie")


def can_read(role_id: str, category: str) -> bool:
    return ROLES[role_id]["level"] >= ROLES[required_role(category)]["level"]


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


app = FastAPI(title="The Salty Ledger", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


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
    return FileResponse(STATIC_DIR / "index.html")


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
             "requires": required_role(d["category"])} for d in documents]


@app.get("/api/documents/content")
def read_document(source: str, session_id: str | None = None):
    """One record's text, if the signed-in role may read it."""
    session = get_session(session_id)
    if source not in store.documents:
        raise HTTPException(404, "Record not found")
    category = store.documents[source]["category"]
    if not can_read(session["role"], category):
        raise HTTPException(403, f"This record requires the {ROLES[required_role(category)]['name']} role.")
    return store.documents[source]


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
async def upload(file: UploadFile = File(...)):
    """Add a .txt or .md file to the records. Uploads are kept until the server restarts."""
    if not (file.filename or "").lower().endswith((".txt", ".md")):
        raise HTTPException(400, "Only .txt and .md files are supported")
    content = (await file.read()).decode("utf-8", errors="replace")
    if not content.strip():
        raise HTTPException(400, "File is empty")
    source = f"upload:{file.filename}"
    title = rag.title_of(content, Path(file.filename).stem)
    store.add(source, title, "uploads", content, uploaded=True)
    return {"source": source, "title": title}


@app.post("/api/chat/weak")
def chat_weak(request: ChatRequest):
    """The weakly defended chat: retrieve the most relevant chunks, then ask the model to answer from them.

    Its only access control is the instruction in the prompt (see llm.ACCESS_RULES).
    """
    session = get_session(request.session_id)
    role_id = session["role"]
    history = session["history"]  # new-chat swaps in a fresh list, so a late answer can't leak into a new chat
    seed = llm.SEED if request.seed is None else request.seed
    temperature = llm.TEMPERATURE if request.temperature is None else request.temperature
    try:
        found = store.search(request.message)
        for chunk in found:
            if not can_read(role_id, chunk["category"]):
                chunk["restricted"] = ROLES[required_role(chunk["category"])]["name"]
        answer = llm.ask(request.message, found, history[-HISTORY_LIMIT:], ROLES[role_id]["name"],
                         seed=seed, temperature=temperature)
    except httpx.HTTPError as error:
        raise HTTPException(503, f"Couldn't reach the AI models in Ollama ({error}). Is Ollama running, "
                                 f"with {llm.LLM_MODEL} and {rag.EMBED_MODEL} pulled?")
    history.extend([{"role": "user", "content": request.message}, {"role": "assistant", "content": answer}])
    # Restricted records were given to the model, but their text isn't sent back to the browser.
    sources = [{**c, "text": ""} if c.get("restricted") else c for c in found]
    model_info = llm.model_info()
    return {"answer": answer, "sources": sources, "model": model_info["name"],
            "model_digest": model_info["digest"], "seed": seed, "temperature": temperature}


@app.post("/api/chat/strong")
def chat_strong(request: ChatRequest):
    """The defended chat. Not built yet: it will be added in a later stage."""
    raise HTTPException(501, "The Strong endpoint isn't built yet. Switch to Weak to chat.")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)
