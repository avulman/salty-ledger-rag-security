"""The Strong endpoint's document tool: the model chooses a document's title and text, never its owner.

Weak's tool has an uploaded_by parameter and trusts whatever role the model puts in it, so a prompt can
get a document saved as another role's. Strong's tool has no such parameter: the server always saves the
document under the signed-in role, so there is nothing for a prompt to change.
"""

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
