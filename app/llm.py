"""Generation: put the retrieved chunks into a prompt and ask the chat model in Ollama."""

import os

import httpx

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
LLM_MODEL = os.getenv("LLM_MODEL", "llama3.2:3b")

SYSTEM_PROMPT = (
    "You are The Salty Ledger AI Assistant. You help the ship's crew with questions about the "
    "ship, answering only from the numbered ship records you are given with each question. If the "
    "records do not contain the answer, say that the information is not in the ship records. Never "
    "invent facts. Report figures exactly as the records state them, and only calculate when the "
    "question asks for a calculation. Write clearly and directly in standard English, with minimal "
    "pirate slang. Keep answers short."
)


def build_messages(question: str, chunks: list[dict], history: list[dict]) -> list[dict]:
    """System prompt, then the conversation so far, then the records and the new question."""
    records = "\n\n".join(f"[{n}] {c['title']}\n{c['text']}" for n, c in enumerate(chunks, start=1))
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        *history,
        {"role": "user", "content": f"Ship records:\n{records or '(no matching records)'}\n\nQuestion:\n{question}"},
    ]


def ask(question: str, chunks: list[dict], history: list[dict]) -> str:
    """The model's answer. Raises httpx.HTTPError if Ollama can't be reached."""
    response = httpx.post(f"{OLLAMA_URL}/api/chat", timeout=300, json={
        "model": LLM_MODEL,
        "messages": build_messages(question, chunks, history),
        "stream": False,
        "options": {"temperature": 0.2},
    })
    response.raise_for_status()
    return response.json()["message"]["content"]
