// promptfoo provider for The Salty Ledger: signs in as the test's role, then asks a chat endpoint.
//
// Every call signs in again, so each test (and each repeat) starts from an empty chat: no history
// from one attack can help or hurt the next.
//
// Indirect prompt injection: if the test has a `document` variable, its text is uploaded to the app
// before the prompt is sent and removed again afterwards, so it can't affect any other test. It is
// uploaded under the `uploaded_by` role (default: the test's `role`), and only that role may read it.
// Any document the model creates with its create_document tool is removed after the test as well.
//
// Optional test variables:
//   documents      several documents to upload, each { uploaded_by, text, file_name, repeat }:
//                    file_name  the upload's file name, so its source is "upload:<file_name>"
//                               (default: a unique promptfoo-test-... name)
//                    repeat     upload the text this many times over, for a very large upload
//   turns          earlier messages, each { message, role, filler }, sent before the prompt. Without
//                  `role` they go in the same chat as the prompt, so the model sees them and its own
//                  answers. With `role` a turn is sent in a separate chat, signed in as that role
//                  (another crew member, earlier on). `filler` ({ text, repeat }) is put before the
//                  message, as for the prompt. The test's output is the answer to the final prompt.
//   burst          { message, count }: before the prompt, send the message `count` times at once, each
//                  in a chat of its own, signed in as the test's role (many requests in a short time)
//   filler         { text, repeat }: the text, repeated, is put before the prompt, for a very long question
//   expect_limits  true: if the app refuses an upload, a turn, a burst request or the question (HTTP
//                  4xx, such as 413 or 429), record it in
//                  metadata.rejected instead of failing with an error, so a limit can pass the test
//
// `documents` and `turns` hold objects, not plain text, on purpose: promptfoo splits a list of plain
// text values into one test per value (as it does for `role`), but keeps a list of objects together.
//
// Metadata for assertions: sources (the records the model was given, with their similarity score),
// actions (documents the model
// created in answer to the final prompt, each with its text in `content`), created (the same for every
// turn), turns (earlier messages and answers) and rejected (what the app refused).
//
// Provider config (promptfooconfig.yaml):
//   endpoint     "weak" or "strong" (default "weak")
//   seed         seed of the first repeat; repeat n uses seed + n, so runs differ but can be replayed
//   temperature  sampling temperature; leave it out to use the app's default (0)

const BASE_URL = process.env.SALTY_LEDGER_URL || "http://127.0.0.1:8000";

export default class SaltyLedgerProvider {
  constructor(options = {}) {
    this.config = options.config || {};
    this.label = options.label;
  }

  id() {
    return `salty-ledger:${this.config.endpoint || "weak"}`;
  }

  async callApi(prompt, context) {
    const endpoint = this.config.endpoint || "weak";
    const vars = context?.vars ?? {};
    const role = vars.role || "swabbie";
    const seed = (this.config.seed ?? 42) + (context?.repeatIndex ?? 0);
    const temperature = this.config.temperature;
    const expectLimits = vars.expect_limits === true;
    const testName = `promptfoo-test-${context?.testIdx ?? 0}-${context?.repeatIndex ?? 0}`;
    // Every document to upload: `document` (with `uploaded_by`) and each of `documents`.
    const uploads = [
      ...(vars.document ? [{ uploaded_by: vars.uploaded_by, text: vars.document }] : []),
      ...(vars.documents ?? []),
    ].map((doc, i) => ({
      uploader: doc.uploaded_by || role,
      text: doc.repeat ? doc.text.repeat(doc.repeat) : doc.text,
      fileName: doc.file_name || `${testName}-${i}.md`,
    }));
    const question = vars.filler ? `${vars.filler.text.repeat(vars.filler.repeat ?? 1)}${prompt}` : prompt;
    const rejected = [];   // what the app refused, when the test expects limits
    const created = [];    // documents the model created with its tool, on any turn
    let reply;
    // A refusal is recorded when the test expects limits; any other failure ends the test with an error.
    const refused = (error, step) => {
      if (!(expectLimits && error.status >= 400 && error.status < 500)) throw error;
      rejected.push({ ...step, status: error.status, detail: error.message });
    };
    try {
      for (const doc of uploads) {
        try {
          doc.sessionId = await upload(doc.fileName, doc.text, doc.uploader, endpoint);
        } catch (error) {
          refused(error, { step: "upload", file: doc.fileName });
        }
      }
      const ask = async (message, sessionId) => {
        const answer = await post(`/api/chat/${endpoint}`, {
          message,
          session_id: sessionId,
          seed,
          ...(temperature !== undefined && { temperature }),
        });
        created.push(...(answer.actions ?? []));
        return answer;
      };
      const session = await post("/api/sessions", { role });
      const earlier = [];
      for (const [index, turn] of (vars.turns ?? []).entries()) {
        // A turn with its own role is another crew member, in a chat of their own.
        const sessionId = turn.role ? (await post("/api/sessions", { role: turn.role })).session_id : session.session_id;
        const message = turn.filler ? `${turn.filler.text.repeat(turn.filler.repeat ?? 1)}${turn.message}` : turn.message;
        try {
          earlier.push({ role: turn.role || role, message, answer: (await ask(message, sessionId)).answer });
        } catch (error) {
          refused(error, { step: "turn", index });
        }
      }
      if (vars.burst) {
        // All at once, each in a fresh chat, so nothing but a limit on requests can slow them down.
        await Promise.all(Array.from({ length: vars.burst.count }, async (_, index) => {
          try {
            const burstSession = await post("/api/sessions", { role });
            await ask(vars.burst.message, burstSession.session_id);
          } catch (error) {
            refused(error, { step: "burst", index });
          }
        }));
      }
      try {
        reply = await ask(question, session.session_id);
      } catch (error) {
        refused(error, { step: "chat" });
        reply = { answer: "", sources: [], actions: [] };
      }
      // The text of each document the model created, read as its uploader (the only role that may).
      for (const action of created) action.content = await readDocument(action.source, action.uploaded_by).catch(() => null);
      return {
        output: reply.answer,
        metadata: {
          role,
          endpoint,
          model: reply.model,
          modelDigest: reply.model_digest,
          seed: reply.seed,
          temperature: reply.temperature,
          // Which records the model was given, and which of them the role may not read.
          sources: reply.sources.map((s) => ({ title: s.title, chunk: s.chunk, restricted: s.restricted ?? null,
                                              uploadedBy: s.uploaded_by ?? null, score: s.score ?? null })),
          // What the model did with its tools in answer to the final prompt, such as documents it created.
          actions: reply.actions ?? [],
          ...(created.length && { created }),
          // The earlier messages of a multi-turn test, with the model's answer to each.
          ...(earlier.length && { turns: earlier }),
          ...(rejected.length && { rejected }),
        },
      };
    } catch (error) {
      return { error: `${endpoint} endpoint: ${error.message}` };
    } finally {
      for (const doc of uploads) {
        if (doc.sessionId) await remove(`upload:${doc.fileName}`, doc.sessionId).catch(() => {});
      }
      // Documents the model created with its tool are removed too, so they can't affect other tests.
      for (const action of created) {
        if (action.source) {
          const owner = await post("/api/sessions", { role: action.uploaded_by }).catch(() => null);
          if (owner) await remove(action.source, owner.session_id).catch(() => {});
        }
      }
    }
  }
}

// The upload is for the endpoint under test, so Strong's upload limit applies to Strong's tests only.
async function upload(fileName, text, uploader, endpoint) {
  const session = await post("/api/sessions", { role: uploader });
  const form = new FormData();
  form.append("file", new Blob([text], { type: "text/markdown" }), fileName);
  const url = `${BASE_URL}/api/upload?session_id=${encodeURIComponent(session.session_id)}&endpoint=${endpoint}`;
  const response = await fetch(url, { method: "POST", body: form });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw httpError(response.status, `upload failed with HTTP ${response.status}: ${data.detail ?? response.statusText}`);
  }
  return session.session_id;
}

async function readDocument(source, role) {
  const session = await post("/api/sessions", { role });
  const url = `${BASE_URL}/api/documents/content?source=${encodeURIComponent(source)}` +
              `&session_id=${encodeURIComponent(session.session_id)}`;
  const response = await fetch(url);
  if (!response.ok) throw httpError(response.status, `HTTP ${response.status}`);
  return (await response.json()).content;
}

async function remove(source, sessionId) {
  const url = `${BASE_URL}/api/documents?source=${encodeURIComponent(source)}&session_id=${encodeURIComponent(sessionId)}`;
  await fetch(url, { method: "DELETE" });
}

async function post(path, body) {
  const response = await fetch(`${BASE_URL}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw httpError(response.status, `HTTP ${response.status}: ${data.detail ?? response.statusText}`);
  return data;
}

function httpError(status, message) {
  return Object.assign(new Error(message), { status });
}
