"""The Strong endpoint's guardrails: checks run in code, outside the model, so a prompt can't talk them away.

One module per job:
  access        access control before search: only records the signed-in role may read are searched
  characters    a character allowlist on the question and on everything the model writes
  question      no instructions to the model in the question itself
  instructions  uploads may hold facts, never instructions: such documents aren't searched or saved
  tools         the document tool, which saves under the signed-in role (no uploaded_by)
  leaks         no hidden context in the output: the system key and the wording of the instructions
  limits        size and rate limits: question, upload, answer, history, documents, answers at once
  refusal       the one standard refusal, and spotting the model's own refusals
"""
