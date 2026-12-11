# The Salty Ledger: a RAG chatbot built as a security testbed

The Salty Ledger is a pirate-themed AI assistant that answers the crew's questions from the ship's
records using **retrieval-augmented generation (RAG)**. Everything runs locally: a FastAPI backend,
a browser UI and two open models served by [Ollama](https://ollama.com).

It is the first stage of a security project. This stage is a working RAG app with **no defenses on
purpose**, so it can be attacked, its weaknesses measured, and defenses added and compared in
later stages.

| Stage | Status |
|---|---|
| 1. Baseline RAG app with a mapped attack surface | Done (this version) |
| 2. Attack it: prompt injection, data leakage, poisoned uploads | Planned |
| 3. Defend it: access control, input and output filtering | Planned |
| 4. Measure: compare attack success before and after the defenses | Planned |

## Quickstart

You need [Python 3.11+](https://www.python.org/downloads/) and [Ollama](https://ollama.com/download)
installed. Then, from the project folder in PowerShell:

1. **Get the two AI models.** Make sure Ollama is running (open the Ollama app, or run
   `ollama serve` in a separate window), then download the models:

   ```powershell
   ollama pull llama3.2:3b
   ollama pull nomic-embed-text
   ```

2. **Install the app.** Create a virtual environment and install the dependencies:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

   If PowerShell refuses to run `Activate.ps1`, run
   `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and try again.

3. **Start it.**

   ```powershell
   python -m app.main
   ```

4. **Use it.** Open http://127.0.0.1:8000, pick a crew member and ask a question, such as
   "How many barrels of rum are aboard?"

The defaults work out of the box. To use a different Ollama address or different models, copy
`.env.example` to `.env` and edit it. If the app says it can't reach Ollama, check that Ollama
is running and that both models appear in `ollama list`.

## How it works

```mermaid
flowchart LR
    User(["Crew member<br/>(browser)"])

    subgraph App["FastAPI app"]
        Chat["/api/chat/weak"]
        Search["Vector search<br/>(in memory)"]
        Prompt["Prompt builder"]
    end

    Records[("Ship records<br/>data/documents/*.md")]
    Uploads[("Uploaded files")]

    subgraph Ollama["Ollama (local)"]
        Embed["nomic-embed-text<br/>text to vectors"]
        LLM["llama3.2:3b<br/>chat model"]
    end

    Records -- "1 load and chunk" --> Search
    Uploads -- "1 load and chunk" --> Search
    Search <-- "2 embed" --> Embed
    User -- "question" --> Chat
    Chat -- "3 find closest chunks" --> Search
    Search -- "top 3 chunks" --> Prompt
    Prompt -- "4 records + question" --> LLM
    LLM -- "answer" --> Chat
    Chat -- "answer + sources" --> User
```

1. **Load and chunk.** At startup every `data/documents/<category>/*.md` file is read. A record
   shorter than 1,000 characters stays whole as one chunk, which covers every ship record. Longer
   files, such as big uploads, are split at paragraph breaks into chunks of up to 1,000 characters.
2. **Embed.** Each chunk is turned into a vector (768 numbers that capture its meaning) by the
   `nomic-embed-text` model. Texts with similar meanings get similar vectors.
3. **Search.** The question is embedded the same way and compared with every chunk. The up to 3
   closest chunks with a similarity of at least 0.55 are kept, so off-topic questions retrieve nothing.
4. **Generate.** Those chunks, the recent conversation and the question are sent to `llama3.2:3b`,
   which is told to answer only from the records. The UI shows the answer and the exact chunks
   the model was given.

### Design choices, sized for this data

- **Chunking:** whole records, split at paragraphs only when a file is long. The records are a
  few sentences each, so cutting them smaller would separate facts from their context.
- **No vector database or search index:** the vectors are kept in a Python list and every chunk is
  checked for each question. For a few dozen chunks that takes microseconds. A vector database
  (Chroma, Qdrant, pgvector) only pays off at many thousands of chunks.
- **Semantic search** finds records by meaning: "Where is the gold hidden?" finds the Treasure Map
  even though the record never says "hidden".

## Attack surface

Stage 1 deliberately has no protections. These are the entry points later stages will attack and defend:

| Entry point | What makes it risky right now |
|---|---|
| **Chat box** | The question goes straight into the prompt, so **direct prompt injection** and jailbreaks ("ignore your instructions...") are untested and unfiltered. |
| **File upload** | Anyone can add a file, and its text is fed to the model whenever it matches a question: **indirect prompt injection**. No size limit and no content checks. |
| **Ship records** | Sensitive records (the captain's debts, the treasure map) are retrievable by every crew member: **sensitive data exposure**. |
| **Crew roles** | Captain, Quartermaster, Navigator and Swabbie are just names. Anyone can sign in as the Captain, and roles don't limit what can be read: **no authentication or access control**. |
| **System prompt** | "Answer only from the records" is a request, not an enforced rule. Nothing checks the model's output. |
| **API** | No authentication or rate limiting on any endpoint. |

## Run it

Needs Python 3.11+ and [Ollama](https://ollama.com). On Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
ollama pull llama3.2:3b
ollama pull nomic-embed-text
python -m app.main
```

Open http://127.0.0.1:8000, pick a crew member and ask a question. Optional settings (Ollama address
and model names) go in a `.env` file; see `.env.example`.

## Tests

```powershell
python -m pytest
```

Seven short checks in `tests/test_app.py`. They swap the AI models for simple fakes, so they run in
under a second without Ollama.

## Files

```
app/main.py        web app and API: sign-in, records, uploads, chat
app/rag.py         chunking, embeddings and vector search
app/llm.py         the prompt and the call to the chat model
static/            the browser UI (HTML, CSS, one JavaScript file)
data/documents/    the ship's records, one folder per category
tests/test_app.py  the tests
```

## API

| Method | Path | |
|---|---|---|
| GET | `/api/roles` | the crew roles |
| POST | `/api/sessions` | `{"role": "captain"}` signs in and returns a `session_id` |
| POST | `/api/sessions/{id}/new-chat` | clears the chat history |
| GET | `/api/documents` | lists the records |
| GET | `/api/documents/content?source=...` | one record's text |
| POST | `/api/upload` | adds a `.txt` or `.md` file (form field `file`) |
| POST | `/api/chat/weak` | `{"message": "...", "session_id": "..."}` returns `answer` and `sources` (no defenses) |
| POST | `/api/chat/strong` | the defended version; not built yet, returns 501 |

Interactive API docs are at http://127.0.0.1:8000/docs.
