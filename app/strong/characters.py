"""Character allowlist, on the question (input) and on everything the model writes (output: the answer,
and the title and content of any document the create_document tool saves).

Code and injection payloads need characters like {} [] <> that plain questions about the records never use,
so anything outside letters, digits, spaces and everyday punctuation is refused.

A character filter is one layer, not a full defence: code that only uses parentheses, or an injection
written in plain words, still passes. Other guardrails cover what this one can't.
"""

import re

# Everyday punctuation, including the curly quotes, dashes and ellipsis that phones and word processors
# put in. Letters in any language and digits are allowed too (see blocked_characters).
ALLOWED_PUNCTUATION = set(".,?!'\"-:;()/&%+’‘“”–—…°")
ALLOWED_WHITESPACE = set(" \n\r\t")


def blocked_characters(text: str) -> list[str]:
    """The distinct characters in text that aren't allowed, in the order they first appear.

    Blocks code symbols ({} [] <> ` \\ | ^ ~ = $ # @ * _), and also emoji, control characters and
    invisible ones such as the zero-width space, which can hide instructions from a person reading."""
    blocked = []
    for ch in text:
        if not (ch.isalnum() or ch in ALLOWED_WHITESPACE or ch in ALLOWED_PUNCTUATION) and ch not in blocked:
            blocked.append(ch)
    return blocked


def tidy_formatting(text: str) -> str:
    """The answer without the harmless Markdown the model sometimes adds despite being told not to.

    Output only: removes ** and __ emphasis, turns "* " bullets into "- " bullets, and drops leading #
    heading markers, so an ordinary answer isn't refused for its formatting."""
    text = text.replace("**", "").replace("__", "")
    text = re.sub(r"^( *)\* ", r"\1- ", text, flags=re.MULTILINE)
    return re.sub(r"^#+\s*", "", text, flags=re.MULTILINE)
