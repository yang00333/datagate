// Offline test of the demo agent worker: Gemini is replaced by a scripted fake.
//   node worker/test.mjs
import assert from "node:assert/strict";
import worker, { runAgent } from "./src/index.js";

const env = { GEMINI_API_KEY: "test-key", ALLOWED_ORIGINS: "https://yang00333.github.io" };

// A fake model: first asks for data quality, then a query, then answers using the query result.
function fakeGemini(script) {
  const sent = [];
  const fetchImpl = async (url, init) => {
    const body = JSON.parse(init.body);
    sent.push({ url, headers: init.headers, body });
    const parts = script(sent.length, body);
    return new Response(JSON.stringify({ candidates: [{ content: { role: "model", parts } }] }), { status: 200 });
  };
  return { fetchImpl, sent };
}

// 1. Tool calls run through datagate's rules and results go back to the model.
{
  const { fetchImpl, sent } = fakeGemini((n, body) => {
    if (n === 1) return [{ functionCall: { name: "get_data_quality", args: { dataset: "test_capacity_plan" } }, thoughtSignature: "sig1" }];
    if (n === 2) return [{ functionCall: { name: "query", args: { dataset: "test_capacity_plan",
      where: [{ column: "capacity_gap_hours", op: "<", value: "0" }], aggregate: [{ fn: "count" }] } } }];
    const last = body.contents.at(-1).parts[0].functionResponse.response.result;
    return [{ text: `There are ${last.rows[0].count} short days.` }];
  });
  const out = await runAgent(env, "test_ops", [{ role: "user", text: "Short of tester hours?" }], fetchImpl);
  assert.equal(out.trace.length, 2);
  assert.equal(out.trace[0].result.status, "success");
  assert.match(out.answer, /There are \d+ short days\./);
  assert.equal(sent[0].headers["x-goog-api-key"], "test-key");
  assert.ok(!sent[0].url.includes("test-key"), "key must not be in the URL");
  assert.equal(sent[1].body.contents[1].parts[0].thoughtSignature, "sig1", "model turns are sent back unchanged");
  assert.ok(sent[0].body.tools[0].functionDeclarations.find(d => d.name === "list_datasets").parameters === undefined);
}

// 2. A supplier's agent cannot reach hidden columns, and the error goes back to the model.
{
  const { fetchImpl } = fakeGemini(n => n === 1
    ? [{ functionCall: { name: "query", args: { dataset: "test_capacity_plan", select: ["tester_hours"] } } }]
    : [{ text: "Your access does not include tester hours." }]);
  const out = await runAgent(env, "materials_supplier", [{ role: "user", text: "Tester hours?" }], fetchImpl);
  assert.match(out.trace[0].error, /Unknown column 'tester_hours'/);
}

// 3. HTTP layer: CORS, validation, missing key.
const req = (body, origin = "https://yang00333.github.io") => new Request("https://w.example/chat", {
  method: "POST", headers: { "content-type": "application/json", Origin: origin }, body: JSON.stringify(body) });
{
  let res = await worker.fetch(req({ client: "pond_ops", messages: [{ role: "user", text: "hi" }] }, "https://evil.example"), env);
  assert.equal(res.status, 403);
  res = await worker.fetch(req({ client: "admin", messages: [{ role: "user", text: "hi" }] }), env);
  assert.equal(res.status, 400);
  res = await worker.fetch(req({ client: "pond_ops", messages: [{ role: "user", text: "x".repeat(601) }] }), env);
  assert.equal(res.status, 400);
  res = await worker.fetch(req({ client: "pond_ops", messages: [{ role: "user", text: "hi" }] }), {});
  assert.equal(res.status, 503); // default origin is the GitHub page; with no API key the worker says so
  res = await worker.fetch(new Request("https://w.example/chat", { method: "OPTIONS", headers: { Origin: "https://yang00333.github.io" } }), env);
  assert.equal(res.status, 204);
  assert.equal(res.headers.get("access-control-allow-origin"), "https://yang00333.github.io");
}

// 4. Rate limit is honoured when configured.
{
  const res = await worker.fetch(req({ client: "pond_ops", messages: [{ role: "user", text: "hi" }] }),
    { ...env, LIMITER: { limit: async () => ({ success: false }) } });
  assert.equal(res.status, 429);
}

// 5. Model failures are reported specifically.
{
  const realFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response(JSON.stringify({ error: { message: "User location is not supported for the API use." } }), { status: 400 });
  let res = await worker.fetch(req({ client: "pond_ops", messages: [{ role: "user", text: "hi" }] }), env);
  let body = await res.json();
  assert.equal(res.status, 502);
  assert.equal(body.problem, "location");
  res = await worker.fetch(new Request("https://w.example/health?model=1"), env);
  body = await res.json();
  assert.equal(body.ok, false);
  assert.equal(body.problem, "location");
  assert.match(body.detail, /location is not supported/);
  globalThis.fetch = async () => new Response(JSON.stringify({ candidates: [{ content: { parts: [{ text: "OK" }] } }] }));
  res = await worker.fetch(new Request("https://w.example/health?model=1"), env);
  assert.equal((await res.json()).ok, true);
  res = await worker.fetch(new Request("https://w.example/health?agent=1"), env);
  body = await res.json();
  assert.equal(body.ok, true);
  assert.equal(body.answer, "OK");
  globalThis.fetch = realFetch;
}

// 6. A busy model is retried, then the next model in the chain is used.
{
  const realFetch = globalThis.fetch;
  const seen = [];
  globalThis.fetch = async (url) => {
    seen.push(url.match(/models\/([^:]+):/)[1]);
    if (url.includes("flash-lite")) return new Response('{"error":{"message":"This model is currently experiencing high demand."}}', { status: 503 });
    return new Response(JSON.stringify({ candidates: [{ content: { parts: [{ text: "fallback answer" }] } }] }));
  };
  const out = await runAgent(env, "test_ops", [{ role: "user", text: "hi" }]);
  assert.equal(out.answer, "fallback answer");
  assert.deepEqual(seen, ["gemini-3.1-flash-lite", "gemini-3.1-flash-lite", "gemini-3.5-flash"]);
  // all busy -> clear "busy" error
  globalThis.fetch = async () => new Response('{"error":{"message":"high demand"}}', { status: 503 });
  const res = await worker.fetch(req({ client: "pond_ops", messages: [{ role: "user", text: "hi" }] }), env);
  assert.equal((await res.json()).problem, "busy");
  globalThis.fetch = realFetch;
}

// 7. The last step forces a text answer; an empty turn is retried with tools off; the model is pinned.
{
  const bodies = [];
  const fetchImpl = async (url, init) => {
    const body = JSON.parse(init.body); bodies.push({ url, body });
    if (body.toolConfig) return new Response(JSON.stringify({ candidates: [{ content: { parts: [{ text: "final from data" }] } }] }));
    return new Response(JSON.stringify({ candidates: [{ content: { role: "model", parts: [{ functionCall: { name: "list_datasets", args: {} } }] } }] }));
  };
  const out = await runAgent(env, "pond_ops", [{ role: "user", text: "loop forever" }], fetchImpl);
  assert.equal(out.answer, "final from data");
  assert.equal(bodies.length, 8);
  assert.equal(bodies.at(-1).body.toolConfig.functionCallingConfig.mode, "NONE");
  assert.ok(bodies.every(b => b.url === bodies[0].url), "same model for the whole run");

  const empty = async (url, init) => JSON.parse(init.body).toolConfig
    ? new Response(JSON.stringify({ candidates: [{ content: { parts: [{ text: "recovered" }] } }] }))
    : new Response(JSON.stringify({ candidates: [{ finishReason: "MAX_TOKENS", content: { parts: [] } }] }));
  const out2 = await runAgent(env, "pond_ops", [{ role: "user", text: "trust?" }], empty);
  assert.equal(out2.answer, "recovered");
  assert.equal(out2.meta.finish_reason, "MAX_TOKENS");
}

console.log("worker tests passed");

// Monitoring: a Gemini call that never answers is cut off, logged, and reported (no endless wait).
{
  const hang = (url, init) => new Promise((_, reject) =>
    init.signal.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError"))));
  const env = { GEMINI_API_KEY: "k", MODEL: "m1", FALLBACK_MODELS: "m2", CALL_TIMEOUT_MS: "150", RUN_DEADLINE_MS: "1000" };
  const t0 = Date.now();
  await assert.rejects(runAgent(env, "test_ops", [{ role: "user", text: "hi" }], hang), e => {
    assert.equal(e.kind, "timeout");
    return true;
  });
  assert.ok(Date.now() - t0 < 1500, "gave up quickly");

  // Through the HTTP handler: 502 with the per-call log attached.
  const req = new Request("https://w/chat", { method: "POST", headers: { Origin: "https://yang00333.github.io", "content-type": "application/json" },
    body: JSON.stringify({ client: "test_ops", messages: [{ role: "user", text: "hi" }] }) });
  const realFetch = globalThis.fetch;
  globalThis.fetch = hang;
  try {
    const res = await worker.fetch(req, env);
    const body = await res.json();
    assert.equal(res.status, 502);
    assert.equal(body.problem, "timeout");
    assert.equal(body.meta.calls.length, 2);                 // m1 timed out, then m2 timed out
    assert.deepEqual(body.meta.calls.map(c => c.model), ["m1", "m2"]);
    assert.ok(body.meta.calls.every(c => c.kind === "timeout" && c.ms >= 100));
  } finally { globalThis.fetch = realFetch; }

  // Successful runs carry timings per call.
  const ok = async () => new Response(JSON.stringify({ candidates: [{ content: { role: "model", parts: [{ text: "Done." }] }, finishReason: "STOP" }],
    usageMetadata: { promptTokenCount: 10, candidatesTokenCount: 2 } }));
  const out = await runAgent(env, "test_ops", [{ role: "user", text: "hi" }], ok);
  assert.equal(out.meta.calls.length, 1);
  assert.equal(out.meta.calls[0].tokens.in, 10);
  assert.ok(typeof out.meta.total_ms === "number" && out.meta.rid);
  console.log("monitoring tests passed");
}

// Owner dashboard: password-protected, stores one entry per request in KV.
export function fakeKV() {
  const m = new Map();
  return {
    m,
    async put(k, v, o = {}) { m.set(k, { v, meta: o.metadata }); },
    async get(k, type) { const e = m.get(k); return e ? (type === "json" ? JSON.parse(e.v) : e.v) : null; },
    async list({ prefix = "", limit = 1000 } = {}) {
      const keys = [...m.keys()].filter(k => k.startsWith(prefix)).sort().slice(0, limit).map(name => ({ name, metadata: m.get(name).meta }));
      return { keys, list_complete: true };
    },
  };
}
{
  const LOGS = fakeKV();
  const waits = [];
  const ctx = { waitUntil: p => waits.push(p) };
  const ok = async () => new Response(JSON.stringify({ candidates: [{ content: { role: "model", parts: [{ text: "Fine." }] }, finishReason: "STOP" }] }));
  const env = { GEMINI_API_KEY: "k", MODEL: "m1", FALLBACK_MODELS: "", ADMIN_TOKEN: "s3cret-pass", LOGS };
  const realFetch = globalThis.fetch;
  globalThis.fetch = ok;
  try {
    for (const text of ["first question", "second question"]) {
      const res = await worker.fetch(new Request("https://w/chat", { method: "POST",
        headers: { Origin: "https://yang00333.github.io", "content-type": "application/json" },
        body: JSON.stringify({ client: "test_ops", messages: [{ role: "user", text }] }) }), env, ctx);
      assert.equal(res.status, 200);
      await new Promise(r => setTimeout(r, 2));
    }
  } finally { globalThis.fetch = realFetch; }
  await Promise.all(waits);
  assert.equal(LOGS.m.size, 2);

  // The page itself loads for anyone; the data needs the password.
  const page = await worker.fetch(new Request("https://w/admin"), env, ctx);
  assert.equal(page.status, 200);
  assert.match(await page.text(), /datagate backend/);
  for (const auth of [undefined, "Bearer wrong", "Bearer s3cret-pas"]) {
    const r = await worker.fetch(new Request("https://w/admin/api/logs", { headers: auth ? { Authorization: auth } : {} }), env, ctx);
    assert.equal(r.status, 401);
  }
  const H = { headers: { Authorization: "Bearer s3cret-pass" } };
  const list = await (await worker.fetch(new Request("https://w/admin/api/logs", H), env, ctx)).json();
  assert.equal(list.items.length, 2);
  assert.equal(list.items[0].q, "second question");            // newest first
  assert.ok(list.items.every(i => i.ok && i.path === "chat" && i.n === 1));
  const one = await (await worker.fetch(new Request("https://w/admin/api/log?key=" + encodeURIComponent(list.items[0].key), H), env, ctx)).json();
  assert.equal(one.answer, "Fine.");
  assert.equal(one.calls.length, 1);

  // No password configured: the API refuses everything.
  const r = await worker.fetch(new Request("https://w/admin/api/logs", H), { ...env, ADMIN_TOKEN: undefined }, ctx);
  assert.equal(r.status, 503);
  console.log("admin tests passed");
}
