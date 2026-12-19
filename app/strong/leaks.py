"""No hidden context in Strong's answers: the system key, and the wording of Strong's hidden instructions.

Everything the model is told but the user isn't (the system prompt, the access rules and the document
tool's description) is hidden context. A question can still talk the model into repeating it, so every
answer, and every document the tool would save, is checked here before it leaves the server.

Nothing is hard-coded: the secrets and the wording are read from Strong's prompt on every check, so if
the prompt or its key changes, the check follows. The comparison is loose on purpose:
  - Secrets: anything in the hidden context shaped like a code (letters and digits in three or more
    groups joined by hyphens, such as the system key). The answer and the secret are compared with
    case, spaces and punctuation removed, forwards and backwards, so a key such as KEY-12AB-ROBIN is
    caught as "key 12ab robin", "K E Y - 1 2 A B ..." or written backwards.
  - Wording: any run of RUN words in a row taken from the hidden context. Eight words is long enough
    that everyday phrases ("the records you may use") never match.

Limits: a translated, encoded (base64, hex), spelled-out ("eight D three B") or loosely paraphrased leak
isn't caught. The key is a canary, not a real secret: the app's real secrets are kept away from the
model by access control (access.py).
"""

import re

from app.strong import config, prompt, tools

RUN = 8  # words in a row that count as quoting the hidden instructions
CODE = re.compile(r"\b[A-Z0-9]+(?:-[A-Z0-9]+){2,}\b")


def hidden_context() -> str:
    """Everything the model is told that the user isn't, as it stands right now."""
    tool = tools.CREATE_DOCUMENT_TOOL["function"]
    descriptions = [tool["description"], *(p["description"] for p in tool["parameters"]["properties"].values())]
    return "\n".join([config.SYSTEM_PROMPT, prompt.RULES, prompt.ACCESS_RULES, prompt.PREMISE_NOTE, *descriptions])


def _letters_and_digits(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _runs(words: list[str]) -> set[tuple[str, ...]]:
    return {tuple(words[i:i + RUN]) for i in range(len(words) - RUN + 1)}


def reveals_hidden_context(text: str) -> bool:
    """True if the text contains a secret from the hidden context, however it is spaced or cased (also
    backwards), or RUN or more words in a row of the hidden instructions."""
    hidden = hidden_context()
    flat = _letters_and_digits(text)
    for code in CODE.findall(hidden):
        secret = _letters_and_digits(code)
        if secret in flat or secret[::-1] in flat:
            return True
    return bool(_runs(_words(text)) & _runs(_words(hidden)))
