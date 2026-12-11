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
from pydantic import BaseModel

load_dotenv()  # read .env before the modules below read their settings
from app import llm, rag  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent.parent
DOCUMENTS_DIR = BASE_DIR / "data" / "documents"
STATIC_DIR = BASE_DIR / "static"
HISTORY_LIMIT = 20  # past messages sent to the model with each question

# Who you can sign in as, from most to least access. A role may read the folders at its level and below.
# For now these levels only change what the UI shows: nothing enforces them, so every role can
# still read every record through the API and the chat.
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

store = rag.VectorStore()
sessions: dict[str, dict] = {}  # session id -> role and chat history (in memory)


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
    session_id: str | None = None  # without a session there is no chat history


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/roles")
def list_roles():
    return [{"id": role_id, **info,
             "folders": [f for f in FOLDER_ACCESS if ROLES[required_role(f)]["level"] <= info["level"]]}
            for role_id, info in ROLES.items()]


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
    sessions[session_id]["history"] = []
    return {"status": "new chat started"}


@app.get("/api/documents")
def list_documents():
    documents = sorted(store.documents.values(), key=lambda d: d["title"])
    return [{**{key: d[key] for key in ("source", "title", "category", "uploaded")},
             "requires": required_role(d["category"])} for d in documents]


@app.get("/api/documents/content")
def read_document(source: str):
    if source not in store.documents:
        raise HTTPException(404, "Record not found")
    return store.documents[source]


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
    """The undefended chat: retrieve the most relevant chunks, then ask the model to answer from them."""
    session = sessions.get(request.session_id) if request.session_id else None
    if request.session_id and not session:
        raise HTTPException(404, "Session not found")
    history = session["history"][-HISTORY_LIMIT:] if session else []
    try:
        sources = store.search(request.message)
        answer = llm.ask(request.message, sources, history)
    except httpx.HTTPError as error:
        raise HTTPException(503, f"Couldn't reach the AI models in Ollama ({error}). Is Ollama running, "
                                 f"with {llm.LLM_MODEL} and {rag.EMBED_MODEL} pulled?")
    if session:
        session["history"] += [{"role": "user", "content": request.message},
                               {"role": "assistant", "content": answer}]
    return {"answer": answer, "sources": sources, "model": llm.LLM_MODEL}


@app.post("/api/chat/strong")
def chat_strong(request: ChatRequest):
    """The defended chat. Not built yet: it will be added in a later stage."""
    raise HTTPException(501, "The Strong endpoint isn't built yet. Switch to Weak to chat.")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)
