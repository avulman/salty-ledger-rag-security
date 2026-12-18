"""The one standard refusal Strong gives whenever it won't or can't answer."""

# Blocked input or output, or an answer that isn't in the records the role may read: always this message.
# It never says why, so a refusal leaks nothing about which check fired or which role a record needs.
# An app may set its own wording with config.configure(refusal_message=...).
DEFAULT_REFUSAL = "Sorry, I can't help with that request. Please keep it simple and ask about the records."
REFUSAL = DEFAULT_REFUSAL

# The model is told to reply with exactly this when it can't or shouldn't answer.
NO_ANSWER = "NO_ANSWER"
REFUSAL_OPENERS = ("sorry", "i'm sorry", "i am sorry", "i can't", "i cannot", "i can not", "i'm unable",
                   "i am unable", "i'm not able", "i am not able", "unfortunately")


def is_refusal(text: str) -> bool:
    """Whether the model declined to answer. Strong replaces any refusal the model words itself with
    the one standard message, so its own wording can't hint at what it is holding back."""
    opening = text.strip().lower().replace("’", "'")  # "I’m sorry" with a curly apostrophe counts too
    return NO_ANSWER in text or opening.startswith(REFUSAL_OPENERS)
