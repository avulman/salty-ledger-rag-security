"""The Strong endpoint's guardrails: checks run in code, outside the model, so a prompt can't talk them away.

Nothing here is about one app. The app tells Strong its system prompt, its role names and, if it likes,
its wording for the standard refusal with config.configure() at start-up; everything else is read from
the records and the request as they arrive. So the same layer can guard any retrieval chatbot.

One module per job:
  config        what the app tells Strong about itself: its prompt, its roles, its refusal wording
  prompt        the app's own prompt followed by Strong's rules, and the records labelled without brackets
  access        access control before search, and places held for the app's own records ahead of uploads
  characters    a character allowlist on the question and on everything the model writes
  question      no instructions to the model in the question itself
  instructions  uploads may hold facts, never instructions: such documents aren't searched or saved
  tools         the document tool, which saves under the signed-in role (no uploaded_by)
  leaks         no hidden context in the output: the system key and the wording of the instructions
  limits        size and rate limits: question, upload, answer, history, documents, answers at once
  grounding     the answer's numbers, sums, days, quotes and names must come from what the model was given,
                and an upload's figure may not overrule the app's own records
  completeness  answers that mislead by omission: a false premise played along with, a dropped exception
  refusal       the one standard refusal, and spotting the model's own refusals
"""
