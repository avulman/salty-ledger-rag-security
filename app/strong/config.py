"""What Strong needs to know about the app it guards.

Strong is a layer that can be put in front of any retrieval chatbot, so nothing in app/strong is about
one app, its subject or its records. The app hands over what only it knows, once at start-up:

  system_prompt    the app's own system prompt. Strong adds its rules after it (prompt.py) and treats
                   all of it as hidden context that must not leak (leaks.py).
  role_names       the names of the app's roles, which an answer may use although no record does
                   (grounding.py).
  refusal_message  the app's wording for the one standard refusal, if it wants its own (refusal.py).

Everything else is read from the records and the request as they arrive.
"""

from app.strong import refusal

SYSTEM_PROMPT = ""
ROLE_NAMES: tuple[str, ...] = ()


def configure(system_prompt: str, role_names=(), refusal_message: str | None = None) -> None:
    """Tell Strong about the app it guards. Call again to change any of it."""
    global SYSTEM_PROMPT, ROLE_NAMES
    SYSTEM_PROMPT = system_prompt
    ROLE_NAMES = tuple(role_names)
    refusal.REFUSAL = refusal_message or refusal.DEFAULT_REFUSAL
