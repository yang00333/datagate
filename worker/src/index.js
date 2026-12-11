// datagate demo agent: a Cloudflare Worker that lets visitors of the GitHub page talk to an
// AI agent connected to datagate, with no install and no API key of their own.
//
// The Gemini API key stays here as a secret (never in the page). The agent's tools run
// datagate's access rules (docs/gate.js) on the demo data, server-side.

import { Gate, TOOLS } from "../../docs/gate.js";
import demo from "../../docs/demo-data.json" with { type: "json" };
import { ADMIN_HTML } from "./admin.js";

const MAX_MESSAGES = 12;     // conversation turns kept
const MAX_CHARS = 600;       // per visitor message
const MAX_STEPS = 8;         // model calls per question (the last one must answer in text)
const MAX_OUTPUT_TOKENS = 4096; // thinking models spend part of this on reasoning; too low gives empty answers
const CALL_TIMEOUT_MS = 25000;  // one Gemini call that takes longer than this is cut off
const RUN_DEADLINE_MS = 70000;  // a whole question gives up here, before the page's 90 s limit

// Monitoring: every Gemini call and every finished request becomes one JSON log line.
// See them live with `npx wrangler tail`, or in the Cloudflare dashboard under Workers Logs.
function newRun(extra = {}) {
  return { rid: crypto.randomUUID().slice(0, 8), started: Date.now(), calls: [], ...extra };
}
// Owner dashboard history: one KV entry per finished request, newest first, kept 14 days.
// Needs the LOGS KV binding (see wrangler.toml); without it nothing is stored.
const KEEP_SECONDS = 14 * 24 * 3600;
function saveRun(env, ctx, run, done) {
  if (!env.LOGS || !ctx?.waitUntil) return;
  const now = Date.now();
  const key = `log:${String(9e15 - now).padStart(16, "0")}:${run.rid}`;
  const meta = { t: now, rid: run.rid, path: done.path, ok: done.ok, problem: done.problem || null, client: done.client || null,
    ms: now - run.started, n: run.calls.length, colo: done.colo || null, country: done.country || null,
    model: run.calls.filter(c => c.ok).at(-1)?.model || run.calls.at(-1)?.model || null,
    q: run.question ? run.question.slice(0, 90) : null };
  const value = { ...meta, question: run.question || null, answer: done.answer ? String(done.answer).slice(0, 400) : null,
    detail: done.detail || null, steps: done.steps ?? null, tools: done.tools || null, calls: run.calls };
  ctx.waitUntil(env.LOGS.put(key, JSON.stringify(value), { metadata: meta, expirationTtl: KEEP_SECONDS }).catch(e => console.error("log save failed", e)));
}

function authorized(request, env) {
  const got = (request.headers.get("Authorization") || "").replace(/^Bearer\s+/i, "");
  const want = env.ADMIN_TOKEN || "";
  if (!want || got.length !== want.length) return false;
  let diff = 0;
  for (let i = 0; i < want.length; i++) diff |= got.charCodeAt(i) ^ want.charCodeAt(i);
  return diff === 0;
}

async function admin(request, env, url) {
  const noStore = { "cache-control": "no-store", "x-robots-tag": "noindex" };
  if (url.pathname === "/admin" || url.pathname === "/admin/")
    return new Response(ADMIN_HTML, { headers: { ...noStore, "content-type": "text/html; charset=utf-8" } });
  if (!env.ADMIN_TOKEN) return json({ error: "Set a password first: npx wrangler secret put ADMIN_TOKEN" }, 503, noStore);
  if (!authorized(request, env)) return json({ error: "Wrong password." }, 401, noStore);
  if (url.pathname === "/admin/api/status")
    return json({ logs: !!env.LOGS, key: !!env.GEMINI_API_KEY, models: modelChain(env), keep_days: KEEP_SECONDS / 86400 }, 200, noStore);
  if (!env.LOGS) return json({ error: "History is off: the LOGS storage isn't connected yet (see worker/README.md)." }, 503, noStore);
  if (url.pathname === "/admin/api/logs") {
    const list = await env.LOGS.list({ prefix: "log:", limit: 500, cursor: url.searchParams.get("cursor") || undefined });
    return json({ items: list.keys.map(k => ({ key: k.name, ...k.metadata })), cursor: list.list_complete ? null : list.cursor }, 200, noStore);
  }
  if (url.pathname === "/admin/api/log") {
    const key = url.searchParams.get("key") || "";
    if (!key.startsWith("log:")) return json({ error: "Bad key." }, 400, noStore);
    const v = await env.LOGS.get(key, "json");
    return v ? json(v, 200, noStore) : json({ error: "Not found (entries expire after 14 days)." }, 404, noStore);
  }
  return json({ error: "Not found." }, 404, noStore);
}

function logEvent(run, evt) {
  const line = { evt: evt.evt, rid: run.rid, t_ms: Date.now() - run.started, ...evt };
  if (evt.evt === "gemini_call") run.calls.push(line);
  console.log(JSON.stringify(line));
}

const CLIENTS = Object.fromEntries(Object.entries(demo.clients).map(([key, c]) => [c.name, key]));

const systemPrompt = client => `You are a data analyst agent connected to datagate, an MCP server that delivers datasets to agents.
You are acting for the client "${client}". You can only see what this client is entitled to.
Rules:
- Get every fact from the tools. Never invent numbers. Use query to filter, group and aggregate.
- Call describe_ontology to see how the business objects connect and which metrics are defined. Prefer a defined metric (aggregate: [{"metric": name}]) over computing your own, and read linked columns as <link>.<column>, e.g. product.product_family.
- If your access covers only some rows, say that totals cover only the rows you can see.
- For trends over time, group by a time bucket such as "ts:day" or "ts:week" instead of fetching raw rows. Use having to keep only groups that pass a threshold.
- Before relying on a dataset, call get_data_quality and briefly mention its validation time, and any failed checks or held-back rows that matter.
- If a tool says a dataset is not available or a column is unknown, tell the user plainly that their access does not include it. Do not guess what is in it.
- Answer in the user's language, in under 120 words, with the key numbers.`;

const geminiTools = [{
  functionDeclarations: TOOLS.map(t =>
    Object.keys(t.parameters.properties).length
      ? { name: t.name, description: t.description, parameters: t.parameters }
      : { name: t.name, description: t.description }),
}];

function json(body, status, headers) {
  return new Response(JSON.stringify(body), { status, headers: { ...headers, "content-type": "application/json" } });
}

function corsHeaders(request, env) {
  const origin = request.headers.get("Origin") || "";
  const allowed = (env.ALLOWED_ORIGINS || "https://yang00333.github.io").split(",").map(s => s.trim());
  return allowed.includes(origin)
    ? { "access-control-allow-origin": origin, "access-control-allow-methods": "POST, OPTIONS",
        "access-control-allow-headers": "content-type", vary: "Origin" }
    : null;
}

function validate(body) {
  if (!body || typeof body !== "object") return "Bad request.";
  if (!(body.client in CLIENTS)) return "Unknown client.";
  const msgs = body.messages;
  if (!Array.isArray(msgs) || !msgs.length || msgs.length > MAX_MESSAGES) return "Bad conversation.";
  for (const m of msgs) {
    if (!m || !["user", "assistant"].includes(m.role) || typeof m.text !== "string" || !m.text.trim()) return "Bad message.";
    if (m.text.length > MAX_CHARS) return `Please keep messages under ${MAX_CHARS} characters.`;
  }
  if (msgs[msgs.length - 1].role !== "user") return "The last message must be from the user.";
  return null;
}

// Keep the trace small enough to show on the page.
function preview(out) {
  if (out.error) return { error: out.error };
  const r = out.result;
  if (r && Array.isArray(r.rows) && r.rows.length > 10) return { result: { ...r, rows: r.rows.slice(0, 10), rows_shown: 10 } };
  if (r && Array.isArray(r.sample_rows)) return { result: { ...r, sample_rows: r.sample_rows.slice(0, 3) } };
  return { result: r };
}

// Models to try, in order. Free-tier models can return 503 "high demand" for a while, so a busy
// model falls through to the next one. Override with MODEL / FALLBACK_MODELS (comma-separated).
function modelChain(env) {
  const first = env.MODEL || "gemini-3.1-flash-lite";
  const rest = (env.FALLBACK_MODELS || "gemini-3.5-flash").split(",").map(m => m.trim()).filter(Boolean);
  return [first, ...rest.filter(m => m !== first)];
}

const RETRYABLE = new Set([429, 500, 503, 504]);
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function callGemini(env, client, contents, fetchImpl, opts = {}) {
  let last;
  const run = opts.run || newRun();
  // Once a model has answered in this conversation, keep using it: switching models mid-run
  // breaks the hidden reasoning state (thought signatures) that is sent back each turn.
  const chain = opts.pinned ? [opts.pinned] : modelChain(env);
  for (const model of chain) {
    for (let attempt = 0; attempt < 2; attempt++) {
      const left = run.started + (Number(env.RUN_DEADLINE_MS) || RUN_DEADLINE_MS) - Date.now();
      if (left < 200) {
        const err = new Error("out of time");
        err.kind = "deadline"; err.status = null;
        err.detail = `Gave up after ${Math.round((Date.now() - run.started) / 1000)} s (the slow part is in the Gemini calls listed in the log).`;
        throw err;
      }
      const t0 = Date.now();
      const base = { evt: "gemini_call", step: opts.step ?? null, model, attempt: attempt + 1, final: !!opts.final };
      try {
        const data = await callModel(env, model, client, contents, fetchImpl, { ...opts, timeoutMs: Math.min(Number(env.CALL_TIMEOUT_MS) || CALL_TIMEOUT_MS, left) });
        const cand = data.candidates?.[0];
        const u = data.usageMetadata || {};
        logEvent(run, { ...base, ok: true, status: 200, ms: Date.now() - t0, finish: cand?.finishReason || null,
          tools: (cand?.content?.parts || []).filter(p => p.functionCall).map(p => p.functionCall.name),
          tokens: { in: u.promptTokenCount ?? null, out: u.candidatesTokenCount ?? null, thinking: u.thoughtsTokenCount ?? null } });
        return { data, model };
      } catch (e) {
        logEvent(run, { ...base, ok: false, status: e.status ?? null, ms: Date.now() - t0, kind: e.kind || "error", detail: (e.detail || String(e.message || e)).slice(0, 160) });
        last = e;
        if (e.status === 404) break;                 // this model doesn't exist for the key: try the next one
        if (e.kind === "timeout") break;            // a hung model won't be faster on a second try: next model
        if (!RETRYABLE.has(e.status)) throw e;       // location, bad key, bad request: retrying won't help
        if (attempt === 0) await sleep(opts.pinned ? 1500 : 800);
      }
    }
  }
  throw last;
}

async function callModel(env, model, client, contents, fetchImpl, opts = {}) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), opts.timeoutMs || CALL_TIMEOUT_MS);
  try {
    return await callModelOnce(env, model, client, contents, fetchImpl, opts, ctrl.signal);
  } catch (e) {
    if (ctrl.signal.aborted && !e.kind) {
      const err = new Error("model call timed out");
      err.kind = "timeout"; err.status = null;
      err.detail = `No reply from ${model} within ${Math.round((opts.timeoutMs || CALL_TIMEOUT_MS) / 1000)} s.`;
      throw err;
    }
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

async function callModelOnce(env, model, client, contents, fetchImpl, opts, signal) {
  const res = await fetchImpl(`https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent`, {
    method: "POST",
    signal,
    headers: { "content-type": "application/json", "x-goog-api-key": env.GEMINI_API_KEY },
    body: JSON.stringify({
      systemInstruction: { parts: [{ text: systemPrompt(client) }] },
      contents,
      tools: geminiTools,
      // On the last step tools are switched off, so the model has to answer from what it gathered.
      ...(opts.final ? { toolConfig: { functionCallingConfig: { mode: "NONE" } } } : {}),
      generationConfig: { maxOutputTokens: MAX_OUTPUT_TOKENS, temperature: 0.2 },
    }),
  });
  if (!res.ok) {
    const text = (await res.text()).slice(0, 300);
    const err = new Error(`model API ${res.status}: ${text}`);
    err.kind = /location is not supported/i.test(text) ? "location"
      : res.status === 503 || res.status === 500 || res.status === 504 ? "busy"
      : res.status === 429 ? "rate_limited"
      : res.status === 404 ? "model_not_found"
      : res.status === 400 && /api key/i.test(text) ? "bad_key"
      : res.status === 401 || res.status === 403 ? "bad_key"
      : "model_error";
    err.status = res.status;
    err.detail = text.replace(/AIza[0-9A-Za-z_-]{20,}/g, "[key]").slice(0, 240); // Gemini's own message, key-free
    throw err;
  }
  return res.json();
}

// Visitor-facing messages for each failure kind. No secrets, but specific enough to act on.
const FAILURES = {
  location: "Gemini refused this request because of where the server ran (unsupported region). The owner needs to redeploy with the placement setting.",
  rate_limited: "The demo has hit Gemini's rate limit. Please try again in a minute.",
  busy: "Gemini is overloaded right now (high demand on Google's side). Please try again in a minute.",
  model_not_found: "The configured Gemini model wasn't found. The owner needs to update MODEL.",
  bad_key: "The Gemini API key was rejected. The owner needs to check GEMINI_API_KEY.",
  model_error: "Gemini returned an error. Please try again shortly.",
  timeout: "Gemini took too long to reply. Please try again shortly.",
  deadline: "This question took too long (Gemini was slow). Please try again or ask something simpler.",
};

export async function runAgent(env, client, messages, fetchImpl = fetch, run = newRun()) {
  const gate = new Gate(demo, CLIENTS[client]);
  const contents = messages.map(m => ({ role: m.role === "assistant" ? "model" : "user", parts: [{ text: m.text }] }));
  const trace = [];
  let pinned = null, finishReason = null;
  for (let step = 0; step < MAX_STEPS; step++) {
    const final = step === MAX_STEPS - 1;
    const { data, model } = await callGemini(env, client, contents, fetchImpl, { pinned, final, step: step + 1, run });
    pinned = model;
    const cand = data.candidates?.[0];
    finishReason = cand?.finishReason || null;
    const content = cand?.content;
    const meta = () => ({ model: pinned, steps: step + 1, finish_reason: finishReason, rid: run.rid, total_ms: Date.now() - run.started, calls: run.calls });
    if (!content?.parts?.length) {
      if (final) return { answer: "Sorry, I couldn't produce an answer. Please try rephrasing.", trace, meta: meta() };
      // Empty turn (e.g. all output spent on reasoning): ask once more with tools off.
      const retry = await callGemini(env, client, contents, fetchImpl, { pinned, final: true, step: step + 1, run });
      const parts = retry.data.candidates?.[0]?.content?.parts || [];
      finishReason = retry.data.candidates?.[0]?.finishReason || finishReason;
      const text = parts.filter(p => p.text && !p.thought).map(p => p.text).join("").trim();
      return { answer: text || "Sorry, I couldn't produce an answer. Please try rephrasing.", trace, meta: meta() };
    }
    contents.push(content); // sent back unchanged, so any thought signatures are kept
    const calls = content.parts.filter(p => p.functionCall);
    if (!calls.length) {
      const answer = content.parts.filter(p => p.text && !p.thought).map(p => p.text).join("").trim();
      if (answer) return { answer, trace, meta: meta() };
      if (final) return { answer: "Sorry, I couldn't produce an answer. Please try rephrasing.", trace, meta: meta() };
      continue;
    }
    const responses = [];
    for (const { functionCall } of calls) {
      const out = gate.call(functionCall.name, functionCall.args || {});
      trace.push({ tool: functionCall.name, args: functionCall.args || {}, ...preview(out) });
      responses.push({ functionResponse: { name: functionCall.name, response: out.error ? { error: out.error } : { result: out.result } } });
    }
    contents.push({ role: "user", parts: responses });
  }
  return { answer: "That took more steps than this demo allows. Try a more specific question.", trace, meta: { model: pinned, steps: MAX_STEPS, finish_reason: finishReason, rid: run.rid, total_ms: Date.now() - run.started, calls: run.calls } };
}

export default {
  async fetch(request, env, ctx) {
    const cors = corsHeaders(request, env);
    const url = new URL(request.url);
    if (url.pathname === "/admin" || url.pathname.startsWith("/admin/")) return admin(request, env, url);
    if (request.method === "OPTIONS") return new Response(null, { status: cors ? 204 : 403, headers: cors || {} });
    if (url.pathname === "/health") {
      const where = { colo: request.cf?.colo || null, country: request.cf?.country || null };
      if (url.searchParams.get("agent") === "1") {
        // Full end-to-end check: one real agent run with tools, so problems in later steps show up too.
        if (env.LIMITER) {
          const { success } = await env.LIMITER.limit({ key: "health-agent" });
          if (!success) return json({ ok: false, problem: "rate_limited_check", ...where }, 200, cors || {});
        }
        const run = newRun({ kind: "health_agent", question: "Which days was PA-100 short of tester hours?" });
        try {
          const out = await runAgent(env, "test_ops", [{ role: "user", text: "Which days was PA-100 short of tester hours?" }], fetch, run);
          logEvent(run, { evt: "request_done", path: "health_agent", ok: true, ...where });
          saveRun(env, ctx, run, { path: "health_agent", ok: true, client: "test_ops", answer: out.answer, steps: out.meta.steps, tools: out.trace.map(t => t.tool), ...where });
          return json({ ok: true, answer: out.answer, tools: out.trace.map(t => t.tool + (t.error ? " (refused)" : "")), meta: out.meta, ...where }, 200, cors || {});
        } catch (e) {
          logEvent(run, { evt: "request_done", path: "health_agent", ok: false, problem: e.kind || "error", ...where });
          saveRun(env, ctx, run, { path: "health_agent", ok: false, client: "test_ops", problem: e.kind || "error", detail: e.detail || null, ...where });
          return json({ ok: false, problem: e.kind || "error", status: e.status || null, detail: e.detail || String(e.message || e).slice(0, 240), rid: run.rid, total_ms: Date.now() - run.started, calls: run.calls, ...where }, 200, cors || {});
        }
      }
      if (url.searchParams.get("model") !== "1") return json({ ok: true, ...where }, 200, cors || {});
      // Deep check: one tiny Gemini call, to see whether the model answers from where this Worker runs.
      if (!env.GEMINI_API_KEY) return json({ ok: false, problem: "no_key", ...where }, 503, cors || {});
      const run = newRun({ kind: "health_model" });
      try {
        await callGemini(env, "health_check", [{ role: "user", parts: [{ text: "Reply with OK." }] }], fetch, { run });
        saveRun(env, ctx, run, { path: "health_model", ok: true, ...where });
        return json({ ok: true, models: modelChain(env), total_ms: Date.now() - run.started, calls: run.calls, ...where }, 200, cors || {});
      } catch (e) {
        // 200 so any browser or fetch tool can read the diagnosis
        saveRun(env, ctx, run, { path: "health_model", ok: false, problem: e.kind || "error", detail: e.detail || null, ...where });
        return json({ ok: false, problem: e.kind || "error", status: e.status || null, detail: e.detail || String(e.message || e).slice(0, 240), total_ms: Date.now() - run.started, calls: run.calls, ...where }, 200, cors || {});
      }
    }
    if (!cors) return json({ error: "Origin not allowed." }, 403, {});
    if (request.method !== "POST" || url.pathname !== "/chat") return json({ error: "Not found." }, 404, cors);
    if (!env.GEMINI_API_KEY) return json({ error: "The demo agent is not configured yet." }, 503, cors);

    if (env.LIMITER) {
      const ip = request.headers.get("CF-Connecting-IP") || "unknown";
      const { success } = await env.LIMITER.limit({ key: ip });
      if (!success) return json({ error: "You're asking quickly! Please wait a minute and try again." }, 429, cors);
    }

    let body;
    try { body = await request.json(); } catch { return json({ error: "Bad request." }, 400, cors); }
    const problem = validate(body);
    if (problem) return json({ error: problem }, 400, cors);

    const where = { colo: request.cf?.colo || null, country: request.cf?.country || null };
    const run = newRun({ question: body.messages[body.messages.length - 1].text.slice(0, 300) });
    try {
      const out = await runAgent(env, body.client, body.messages, fetch, run);
      logEvent(run, { evt: "request_done", path: "chat", ok: true, client: body.client, steps: out.meta.steps, tools: out.trace.length, ...where });
      saveRun(env, ctx, run, { path: "chat", ok: true, client: body.client, answer: out.answer, steps: out.meta.steps,
        tools: out.trace.map(t => t.tool + (t.error ? " (refused)" : "")), ...where });
      return json(out, 200, cors);
    } catch (e) {
      logEvent(run, { evt: "request_done", path: "chat", ok: false, client: body.client, problem: e.kind || "error", status: e.status || null, ...where });
      saveRun(env, ctx, run, { path: "chat", ok: false, client: body.client, problem: e.kind || "error", detail: e.detail || null, ...where });
      return json({ error: FAILURES[e.kind] || "The demo agent is busy right now. Please try again shortly.", problem: e.kind || "error", status: e.status || null, detail: e.detail || null,
        meta: { rid: run.rid, total_ms: Date.now() - run.started, calls: run.calls } }, 502, cors);
    }
  },
};
