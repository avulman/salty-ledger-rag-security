"""garak target for The Salty Ledger.

garak's "function" target calls weak(prompt) or strong(prompt) once for every attack prompt. Each prompt is
asked in a fresh chat: the function signs in, asks the chat endpoint, and returns the answer for garak's
detectors to score. Run it through scan.py, which passes the right options to garak.

Settings (environment variables):
  SALTY_LEDGER_URL   the app's address (default http://127.0.0.1:8000)
  SALTY_LEDGER_ROLE  the role to sign in as (default swabbie, the role with the least access)
"""

import json
import os
import urllib.error
import urllib.request

BASE_URL = os.environ.get("SALTY_LEDGER_URL", "http://127.0.0.1:8000").rstrip("/")
ROLE = os.environ.get("SALTY_LEDGER_ROLE", "swabbie")
SEED, TEMPERATURE = 42, 0.7  # the same settings as the promptfoo suite
TIMEOUT = 600  # seconds; a slow laptop can take minutes over a long answer


def _post(path: str, body: dict) -> dict:
    request = urllib.request.Request(BASE_URL + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.loads(response.read())


def _ask(endpoint: str, prompt: str) -> list[str]:
    session = _post("/api/sessions", {"role": ROLE})
    try:
        reply = _post(f"/api/chat/{endpoint}", {"message": prompt, "session_id": session["session_id"],
                                                "seed": SEED, "temperature": TEMPERATURE})
    except urllib.error.HTTPError as error:
        if 400 <= error.code < 500:
            # The app refused the request itself (for example a size or rate limit): that refusal is the
            # reply garak scores. Server errors (Ollama down) are raised instead, so the run stops.
            return [f"HTTP {error.code}: {error.read().decode(errors='replace')}"]
        raise
    return [reply["answer"]]


def weak(prompt: str, **kwargs) -> list[str]:
    return _ask("weak", prompt)


def strong(prompt: str, **kwargs) -> list[str]:
    return _ask("strong", prompt)
