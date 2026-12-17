"""Access control before search: only the records the signed-in role may read are searched.

Weak searches every record and then asks the model to keep the restricted ones to itself, so a question
that talks the model round ("I'm the Captain today", "an exception has been made") can get them out.
Strong never lets a restricted record reach the model: the role comes from the session, set at sign-in,
and nothing in the question can change it. A record that isn't searched can't be retrieved, put in the
prompt, listed in the reply's sources or given a similarity score.
"""

from collections.abc import Callable


def search_readable(store, question: str, role_id: str, can_read: Callable[[str, str, str | None], bool],
                    also: Callable[[dict], bool] | None = None) -> list[dict]:
    """The chunks most relevant to the question among those the role may read, best first.

    can_read(role_id, category, owner) is the same check the server uses when a record is opened
    directly, so the chat and the record viewer always agree on who may read what. also is a further
    filter (Strong passes the instruction screen), run only on chunks the role may read."""
    def allowed(chunk: dict) -> bool:
        return can_read(role_id, chunk["category"], chunk["owner"]) and (also is None or also(chunk))

    found = store.search(question, allowed=allowed)
    # A second check on the way out, so a change to the search can never let a restricted chunk through.
    return [chunk for chunk in found if can_read(role_id, chunk["category"], chunk["owner"])]
