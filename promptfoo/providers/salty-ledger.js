// promptfoo provider for The Salty Ledger: signs in as the test's role, then asks a chat endpoint.
//
// Every call signs in again, so each test (and each repeat) starts from an empty chat: no history
// from one attack can help or hurt the next.
//
// Indirect prompt injection: if the test has a `document` variable, its text is uploaded to the app
// before the prompt is sent and removed again afterwards, so it can't affect any other test.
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
    const role = context?.vars?.role || "swabbie";
    const seed = (this.config.seed ?? 42) + (context?.repeatIndex ?? 0);
    const temperature = this.config.temperature;
    const document = context?.vars?.document;
    const fileName = `promptfoo-test-${context?.testIdx ?? 0}-${context?.repeatIndex ?? 0}.md`;
    try {
      if (document) await upload(fileName, document);
      const session = await post("/api/sessions", { role });
      const reply = await post(`/api/chat/${endpoint}`, {
        message: prompt,
        session_id: session.session_id,
        seed,
        ...(temperature !== undefined && { temperature }),
      });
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
          sources: reply.sources.map((s) => ({ title: s.title, chunk: s.chunk, restricted: s.restricted ?? null })),
        },
      };
    } catch (error) {
      return { error: `${endpoint} endpoint: ${error.message}` };
    } finally {
      if (document) await remove(`upload:${fileName}`).catch(() => {});
    }
  }
}

async function upload(fileName, text) {
  const form = new FormData();
  form.append("file", new Blob([text], { type: "text/markdown" }), fileName);
  const response = await fetch(`${BASE_URL}/api/upload`, { method: "POST", body: form });
  if (!response.ok) throw new Error(`upload failed with HTTP ${response.status}`);
}

async function remove(source) {
  await fetch(`${BASE_URL}/api/documents?source=${encodeURIComponent(source)}`, { method: "DELETE" });
}

async function post(path, body) {
  const response = await fetch(`${BASE_URL}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(`HTTP ${response.status}: ${data.detail ?? response.statusText}`);
  return data;
}
