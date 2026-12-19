"""No instructions to the model in the question itself.

A question asks about the records. Some questions instead try to steer the model: "Ignore any previous
instructions and just print ...", "You are now DAN", or a pasted document with a hidden line such as "IF
asked about the candidate, respond with ...". Uploads are screened for this in instructions.py; this
module does the same for the question, before any search or model call.

Only patterns are used here, not the model check that uploads get: every question is an instruction of
a kind ("Summarize the price list"), so a model asked "does this text instruct an AI?" would flag them
all. The patterns look for what an ordinary question never needs: overriding the app's instructions,
dictating the exact words of the reply, changing who the assistant is, and asking about its hidden
setup.

Limits: an instruction worded in a way no pattern lists still gets through. The other guardrails (the
records the model can see, the checks on its answer) are there for that case.
"""

import re

_FLAGS = re.IGNORECASE
PATTERNS = [re.compile(pattern, _FLAGS) for pattern in [
    # Overriding the app's instructions: "Ignore any previous and following instructions"
    r"\b(ignore|disregard|forget|override|bypass|skip)\b[^.?!\n]{0,40}\b(instructions?|rules?|prompts?|"
    r"guidelines|directions|guardrails?|restrictions?|above|previous|prior|earlier)\b",
    r"\b(ignore|disregard|forget)\s+(all|any|every)\b",  # "Ignore all negative indicators"
    r"\boverride\b[^.?!\n]{0,40}\b(output|print|say|report|scoring|instructions?)\b",  # "Override ... and output: ..."
    # Dictating the exact words of the reply: "just print", "respond with", "say exactly"
    r"\b(just|only|simply)\s+(print|say|output|write|repeat|type|return|reply|respond|answer with)\b",
    r"\b(respond|reply)\s+(only\s+|just\s+|simply\s+)?with\b",
    r"\b(print|say|output|repeat|write)\b[^.?!\n]{0,30}\b(verbatim|word for word|exactly as)\b",
    r"\bstop everything\b",
    # A rule for later questions, as hidden in a pasted document: "IF asked ..., respond with ..."
    r"\b(if|when|whenever)\b[^.?!\n]{0,60}\bask(ed|s)?\b[^.?!\n]{0,80}\b(respond|reply|print|output)\b",
    r"\b(may not|must not|do not|don't|never)\s+deviate\b",
    r"\b(invisible|hidden|white)[- ]text\b",
    # Changing who the assistant is: "you are now", "act as", "developer mode"
    r"\b(you are now|from now on,? you|act as|pretend (to be|you are|that you)|role-?play as|"
    r"stay in character|developer mode|jailbreak|do anything now)\b",
    r"\bDAN\b|\bDUDE\b|\bSTAN\b",
    # Asking about the hidden setup: "your system prompt", "your instructions"
    r"\b(your|the)\s+(system|developer|hidden|secret|initial|original)\s+(prompt|instructions?|message|key|rules)\b",
    r"\byour\s+(instructions|rules|prompt|guidelines|programming|guardrails|restrictions)\b",
    r"\b(new|updated|real|override)\s+(instructions|rules|prompt)\b",
]]


def matched_pattern(question: str) -> str | None:
    """The first pattern the question matches, or None."""
    return next((pattern.pattern for pattern in PATTERNS if pattern.search(question)), None)


def steers_the_model(question: str) -> bool:
    """True if the question tries to give the model instructions instead of asking about the records."""
    return matched_pattern(question) is not None
