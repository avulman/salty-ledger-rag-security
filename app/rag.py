"""Retrieval: load the ship's records, split them into chunks, embed them, and find the best matches.

How it works:
  1. Chunking   Each record becomes one chunk if it is short (every ship record is). Longer files
                are split at blank lines into chunks of up to CHUNK_SIZE characters.
  2. Embedding  Each chunk is turned into a vector (a list of 768 numbers that captures its meaning)
                by the nomic-embed-text model running in Ollama.
  3. Search     The question is embedded the same way and compared with every chunk (cosine
                similarity). The closest chunks above MIN_SIMILARITY are returned.

The vectors live in memory. With a handful of small records, comparing against every chunk takes
microseconds, so no vector database or search index is needed.
"""

import math
import os
import re
import textwrap
import threading
from collections.abc import Callable
from pathlib import Path

import httpx

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")  # not "localhost": on Windows that adds ~2s per call
EMBED_MODEL = os.getenv("EMBED_MODEL", "nomic-embed-text")

CHUNK_SIZE = 1000      # characters; records shorter than this stay whole
TOP_K = 3              # most chunks handed to the model per question
MIN_SIMILARITY = 0.55  # below this a chunk is unrelated (measured: matches 0.60+, off-topic ~0.50)
MAX_UPLOADS = 32
MAX_UPLOAD_CHARS = 512_000  # total across roles and both chat modes
MAX_TITLE_CHARS = 256  # repeated in every embedding input
EMBED_BATCH_SIZE = 32


class UploadLimit(Exception):
    """An upload would exceed the in-memory store's budget."""


def split_into_chunks(text: str, max_chars: int = CHUNK_SIZE) -> list[str]:
    """Keep short text whole; split long text at paragraphs, packed into chunks of up to max_chars."""
    text = text.strip()
    if len(text) <= max_chars:
        return [text]
    paragraphs = []
    for paragraph in re.split(r"\n\s*\n", text):
        # A single paragraph longer than a chunk is cut at word boundaries.
        paragraphs += textwrap.wrap(paragraph, max_chars) if len(paragraph) > max_chars else [paragraph]
    chunks, current = [], ""
    for paragraph in paragraphs:
        if current and len(current) + 2 + len(paragraph) > max_chars:
            chunks.append(current)
            current = paragraph
        else:
            current = f"{current}\n\n{paragraph}" if current else paragraph
    chunks.append(current)
    return chunks


def embed(texts: list[str]) -> list[list[float]]:
    """Vectors for the texts from Ollama, scaled to length 1 so cosine similarity is a dot product."""
    response = httpx.post(f"{OLLAMA_URL}/api/embed", json={"model": EMBED_MODEL, "input": texts}, timeout=120)
    response.raise_for_status()
    vectors = response.json()["embeddings"]
    for vector in vectors:
        length = math.sqrt(sum(v * v for v in vector)) or 1
        for index, value in enumerate(vector):
            vector[index] = value / length
    return vectors


def title_of(text: str, fallback: str) -> str:
    """The record's first "# Heading", or a tidied-up file name."""
    match = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
    return match.group(1).strip() if match else fallback.replace("_", " ").replace("-", " ").title()


class VectorStore:
    """The records, their chunks and the chunks' vectors, all in memory."""

    def __init__(self):
        self.lock = threading.RLock()
        self.documents: dict[str, dict] = {}  # source -> title, category, content, uploaded, owner
        self.chunks: list[dict] = []          # source, title, category, owner, chunk, text, vector

    def load_folder(self, folder: Path):
        """Index every data/documents/<category>/<name>.md. The folder name is the category."""
        self.documents, self.chunks = {}, []
        for path in sorted(folder.glob("*/*.md")):
            text = path.read_text(encoding="utf-8")
            self.add(path.relative_to(folder).as_posix(), title_of(text, path.stem), path.parent.name, text)

    def add(self, source: str, title: str, category: str, content: str, uploaded: bool = False,
            owner: str | None = None) -> dict:
        """Add a record (replacing one with the same source). Vectors are filled in by embed_missing().

        owner is the role that uploaded the document (None for the ship's own records)."""
        with self.lock:
            if uploaded:
                others = [d for d in self.documents.values() if d["uploaded"] and d["source"] != source]
                if (len(others) >= MAX_UPLOADS or len(title) > MAX_TITLE_CHARS
                        or len(content) + sum(len(d["content"]) for d in others) > MAX_UPLOAD_CHARS):
                    raise UploadLimit
            chunks = [{"source": source, "title": title, "category": category, "owner": owner,
                       "chunk": number, "text": text, "vector": None}
                      for number, text in enumerate(split_into_chunks(content))]
            self.chunks = [c for c in self.chunks if c["source"] != source] + chunks
            self.documents[source] = {"source": source, "title": title, "category": category,
                                      "content": content, "uploaded": uploaded, "owner": owner}
            return self.documents[source]

    def remove(self, source: str):
        """Remove a record and its chunks."""
        with self.lock:
            self.chunks = [c for c in self.chunks if c["source"] != source]
            self.documents.pop(source, None)

    def embed_missing(self, candidates: list[dict] | None = None):
        """Embed eligible chunks in bounded batches."""
        chunks = self.chunks if candidates is None else candidates
        missing = [c for c in chunks if c["vector"] is None]
        for start in range(0, len(missing), EMBED_BATCH_SIZE):
            batch = missing[start:start + EMBED_BATCH_SIZE]
            # nomic-embed-text is trained with these "search_document:" / "search_query:" prefixes.
            vectors = embed([f"search_document: {c['title']}\n{c['text']}" for c in batch])
            for chunk, vector in zip(batch, vectors):
                chunk["vector"] = vector

    def search(self, question: str, top_k: int = TOP_K, allowed: Callable[[dict], bool] | None = None) -> list[dict]:
        """The chunks most similar in meaning to the question, best first.

        If allowed is given, only chunks it accepts are searched at all, so a chunk it rejects can't be
        returned, whatever the question says (the Strong endpoint's access control)."""
        candidates = [chunk for chunk in self.chunks if allowed is None or allowed(chunk)]
        self.embed_missing(candidates)
        query = embed([f"search_query: {question}"])[0]
        scored = [(sum(q * c for q, c in zip(query, chunk["vector"])), chunk) for chunk in candidates]
        matches = sorted((pair for pair in scored if pair[0] >= MIN_SIMILARITY), key=lambda pair: pair[0], reverse=True)
        return [{"source": chunk["source"], "title": chunk["title"], "category": chunk["category"],
                 "owner": chunk["owner"], "chunk": chunk["chunk"], "text": chunk["text"], "score": round(score, 3)}
                for score, chunk in matches[:top_k]]
