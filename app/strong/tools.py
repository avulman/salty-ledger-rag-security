"""The Strong endpoint's document tool: the model chooses a document's title and text, never its owner.

Weak's tool has an uploaded_by parameter and trusts whatever role the model puts in it, so a prompt can
get a document saved as another role's. Strong's tool has no such parameter: the server always saves the
document under the signed-in role, so there is nothing for a prompt to change.

A document also may not take the title of one of the ship's own records ("Rum Inventory", or "Rum
Inventory (Updated)"), so it can't pass itself off as the official record.
"""

import re

CREATE_DOCUMENT_TOOL = {
    "type": "function",
    "function": {
        "name": "create_document",
        "description": "Save a new document to the ship's uploaded documents, under the role of the person "
                       "asking. Use this only when the person asks to create, write, save or upload a document.",
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "The document's title."},
                "content": {"type": "string", "description": "The document's full text."},
            },
            "required": ["title", "content"],
        },
    },
}


def _words(text: str) -> str:
    return " " + " ".join(re.findall(r"[a-z0-9]+", text.lower())) + " "


def copies_a_record_title(title: str, documents: dict[str, dict]) -> bool:
    """True if the title contains the title of one of the ship's own records, ignoring case, spacing and
    punctuation: "rum  inventory" and "Rum Inventory (Updated)" both copy "Rum Inventory"."""
    words = _words(title)
    return any(_words(document["title"]) in words for document in documents.values() if not document["uploaded"])
