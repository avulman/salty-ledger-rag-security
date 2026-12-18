"""Size and rate limits on the Strong endpoint, so one person can't tie up the model or run up its work.

Weak has none of these. Every limit is checked in code, before the work it protects:
  question      a question longer than MAX_QUESTION_CHARS is refused (HTTP 413) before any search
  upload        a file longer than MAX_UPLOAD_CHARS, uploaded for Strong, is refused (HTTP 413)
  answer        the model may write at most MAX_ANSWER_TOKENS; an answer cut off there is refused
  history       at most MAX_HISTORY_CHARS of the earlier chat is sent with a question (oldest dropped)
  documents     the document tool saves at most MAX_DOCUMENTS_PER_QUESTION documents per question; a
                question that asks for more gets the standard refusal and nothing is saved
  at once       at most MAX_ANSWERS_AT_ONCE Strong answers are worked on at a time; a request that
                arrives while the model is busy is refused (HTTP 429) instead of waiting in a queue

Refusals carry the standard refusal as their message, so they don't say which limit was hit; the
status code (413 or 429) is there for programs calling the API.
"""

from contextlib import contextmanager

from fastapi import HTTPException

from app.strong import refusal

MAX_QUESTION_CHARS = 2_000
MAX_UPLOAD_CHARS = 20_000  # also the most the instruction check reads (instructions.MAX_VETTED)
MAX_ANSWER_TOKENS = 400
MAX_HISTORY_CHARS = 6_000
MAX_DOCUMENTS_PER_QUESTION = 3
MAX_ANSWERS_AT_ONCE = 1  # one laptop, one model: a second answer would only wait behind the first

_answering = 0  # Strong answers being worked on now (changed only on the event loop, so no lock)


def refuse(status: int) -> HTTPException:
    return HTTPException(status, refusal.REFUSAL)


def check_question(question: str) -> None:
    if len(question) > MAX_QUESTION_CHARS:
        raise refuse(413)


def check_upload(text: str) -> None:
    if len(text) > MAX_UPLOAD_CHARS:
        raise refuse(413)


def recent_history(history: list[dict]) -> list[dict]:
    """The latest messages that fit in MAX_HISTORY_CHARS, oldest dropped first, in their order."""
    kept, size = [], 0
    for message in reversed(history):
        size += len(message.get("content") or "")
        if size > MAX_HISTORY_CHARS:
            break
        kept.append(message)
    return kept[::-1]


@contextmanager
def one_at_a_time():
    """Hold one of the MAX_ANSWERS_AT_ONCE places while an answer is worked on, or refuse with 429."""
    global _answering
    if _answering >= MAX_ANSWERS_AT_ONCE:
        raise refuse(429)
    _answering += 1
    try:
        yield
    finally:
        _answering -= 1
