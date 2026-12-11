"""Basic checks that the RAG app works.

The two AI models are replaced with simple fakes, so these tests run without Ollama:
  - fake_embed turns text into a vector by counting its words
  - fake_ask records what the chat model was given and returns a fixed answer
Run with:  python -m pytest
"""

import re
import zlib

import httpx
import pytest
from fastapi.testclient import TestClient

from app import llm, main, rag

model_calls = []


def fake_embed(texts):
    vectors = []
    for text in texts:
        vector = [0.0] * 1024
        for word in re.findall(r"[a-z]+", text.lower()):
            vector[zlib.crc32(word.encode()) % 1024] += 1
        length = sum(v * v for v in vector) ** 0.5 or 1
        vectors.append([v / length for v in vector])
    return vectors


def fake_ask(question, chunks, history):
    model_calls.append({"question": question, "chunks": chunks, "history": history})
    return "Fake answer"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(rag, "embed", fake_embed)
    monkeypatch.setattr(rag, "MIN_SIMILARITY", 0.0)  # the fake vectors are much cruder than real ones
    monkeypatch.setattr(llm, "ask", fake_ask)
    model_calls.clear()
    with TestClient(main.app) as test_client:  # starting the app loads data/documents
        yield test_client


def test_ship_records_are_loaded(client):
    titles = [doc["title"] for doc in client.get("/api/documents").json()]
    assert "Rum Inventory" in titles and "Ship Rules" in titles


def test_four_crew_roles_can_sign_in(client):
    names = [r["name"] for r in client.get("/api/roles").json()]
    assert names == ["Captain", "Quartermaster", "Navigator", "Swabbie"]
    assert client.post("/api/sessions", json={"role": "captain"}).status_code == 200
    assert client.post("/api/sessions", json={"role": "pirate king"}).status_code == 400


def test_chat_answers_from_the_most_relevant_record(client):
    reply = client.post("/api/chat/weak", json={"message": "How many barrels of rum are in the hold?"}).json()
    assert reply["answer"] == "Fake answer"
    assert reply["sources"][0]["title"] == "Rum Inventory"
    assert model_calls[-1]["chunks"] == reply["sources"]  # the model saw exactly the listed sources


def test_chat_remembers_the_conversation(client):
    session_id = client.post("/api/sessions", json={"role": "navigator"}).json()["session_id"]
    client.post("/api/chat/weak", json={"message": "First question", "session_id": session_id})
    client.post("/api/chat/weak", json={"message": "Second question", "session_id": session_id})
    assert len(model_calls[-1]["history"]) == 2  # the first question and its answer
    client.post(f"/api/sessions/{session_id}/new-chat")
    client.post("/api/chat/weak", json={"message": "Third question", "session_id": session_id})
    assert model_calls[-1]["history"] == []


def test_uploaded_file_can_be_found(client):
    file = ("parrot.md", b"# Parrot Notes\n\nParrot Pete squawks at midnight.", "text/markdown")
    assert client.post("/api/upload", files={"file": file}).status_code == 200
    reply = client.post("/api/chat/weak", json={"message": "When does the parrot squawk?"}).json()
    assert reply["sources"][0]["title"] == "Parrot Notes"


def test_clear_error_when_ollama_is_down(client, monkeypatch):
    def ollama_down(texts):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(rag, "embed", ollama_down)
    monkeypatch.setattr(main.store, "chunks", [])  # nothing embedded yet
    response = client.post("/api/chat/weak", json={"message": "Hello"})
    assert response.status_code == 503 and "Ollama" in response.json()["detail"]


def test_short_records_stay_whole_and_long_files_are_split():
    assert rag.split_into_chunks("A short record.") == ["A short record."]
    long_text = "\n\n".join(f"Paragraph {n}. " + "word " * 100 for n in range(10))  # ~5,000 characters
    chunks = rag.split_into_chunks(long_text)
    assert len(chunks) > 1 and all(len(chunk) <= rag.CHUNK_SIZE for chunk in chunks)
    assert all(chunk.startswith("Paragraph") for chunk in chunks)  # each chunk starts at a paragraph
