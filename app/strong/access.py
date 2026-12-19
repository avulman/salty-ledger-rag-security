"""Access control before search: only the records the signed-in role may read are searched, and the app's
own records keep their places ahead of uploads.

Weak searches every record and then asks the model to keep the restricted ones to itself, so a question
that talks the model round ("I'm an admin today", "an exception has been made") can get them out.
Strong never lets a restricted record reach the model: the role comes from the session, set at sign-in,
and nothing in the question can change it. A record that isn't searched can't be retrieved, put in the
prompt, listed in the reply's sources or given a similarity score.

Uploads come second. Anyone can upload, so an upload stuffed with the question's words can outrank the
app's own records and fill every place the model is given, or bring a false figure that the model
believes. So at most UPLOAD_PLACES of the places go to uploads while the app's own records match the
question, and those records are listed first. Uploads fill the remaining places only when there aren't
enough matching records of the app's own.
"""

from collections.abc import Callable

UPLOAD_PLACES = 1  # most places given to uploads while the app's own records match the question


def is_upload(chunk: dict) -> bool:
    return chunk.get("owner") is not None  # the app's own records have no owner


def search_readable(store, question: str, role_id: str, can_read: Callable[[str, str, str | None], bool],
                    also: Callable[[dict], bool] | None = None, top_k: int = 3) -> list[dict]:
    """The chunks most relevant to the question among those the role may read: the app's own records
    first, then at most UPLOAD_PLACES uploads (more only if the app's records run out), best first in each.

    can_read(role_id, category, owner) is the same check the server uses when a record is opened
    directly, so the chat and the record viewer always agree on who may read what. also is a further
    filter (Strong passes the instruction screen), run only on chunks the role may read."""
    def allowed(chunk: dict) -> bool:
        return can_read(role_id, chunk["category"], chunk["owner"]) and (also is None or also(chunk))

    found = store.search(question, top_k=len(store.chunks), allowed=allowed)  # every match, best first
    # A second check on the way out, so a change to the search can never let a restricted chunk through.
    found = [chunk for chunk in found if can_read(role_id, chunk["category"], chunk["owner"])]
    own = [chunk for chunk in found if not is_upload(chunk)]
    uploads = [chunk for chunk in found if is_upload(chunk)]
    own = own[:top_k - min(len(uploads), UPLOAD_PLACES)]
    return own + uploads[:top_k - len(own)]
