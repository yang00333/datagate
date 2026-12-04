// datagate demo agent: a Cloudflare Worker that lets visitors of the GitHub page talk to an
// AI agent connected to datagate, with no install and no API key of their own.
//
// The Gemini API key stays here as a secret (never in the page). The agent's tools run
// datagate's access rules (docs/gate.js) on the demo data, server-side.

import { Gate, TOOLS } from "../../docs/gate.js";
import demo from "../../docs/demo-data.json" with { type: "json" };

const MAX_MESSAGES = 12;     // conversation turns kept
const MAX_CHARS = 600;       // per visitor message
const MAX_STEPS = 6;         // model calls per question
const MAX_OUTPUT_TOKENS = 800;

const CLIENTS = Object.fromEntries(Object.entries(demo.clients).map(([key, c]) => [c.name, key]));

const systemPrompt = client => `You are a data analyst agent connected to datagate, an MCP server that delivers datasets to agents.
You are acting for the client "${client}". You can only see what this client is entitled to.
Rules:
- Get every fact from the tools. Never invent numbers. Use query to filter, group and aggregate.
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

async function callGemini(env, client, contents, fetchImpl) {
  const model = env.MODEL || "gemini-3.1-flash-lite";
  const res = await fetchImpl(`https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent`, {
    method: "POST",
    headers: { "content-type": "application/json", "x-goog-api-key": env.GEMINI_API_KEY },
    body: JSON.stringify({
      systemInstruction: { parts: [{ text: systemPrompt(client) }] },
      contents,
      tools: geminiTools,
      generationConfig: { maxOutputTokens: MAX_OUTPUT_TOKENS, temperature: 0.2 },
    }),
  });
  if (!res.ok) throw new Error(`model API ${res.status}: ${(await res.text()).slice(0, 300)}`);
  return res.json();
}

export async function runAgent(env, client, messages, fetchImpl = fetch) {
  const gate = new Gate(demo, CLIENTS[client]);
  const contents = messages.map(m => ({ role: m.role === "assistant" ? "model" : "user", parts: [{ text: m.text }] }));
  const trace = [];
  for (let step = 0; step < MAX_STEPS; step++) {
    const data = await callGemini(env, client, contents, fetchImpl);
    const content = data.candidates?.[0]?.content;
    if (!content?.parts?.length) return { answer: "Sorry, I couldn't produce an answer. Please try rephrasing.", trace };
    contents.push(content); // sent back unchanged, so any thought signatures are kept
    const calls = content.parts.filter(p => p.functionCall);
    if (!calls.length) {
      const answer = content.parts.filter(p => p.text && !p.thought).map(p => p.text).join("").trim();
      return { answer: answer || "Sorry, I couldn't produce an answer.", trace };
    }
    const responses = [];
    for (const { functionCall } of calls) {
      const out = gate.call(functionCall.name, functionCall.args || {});
      trace.push({ tool: functionCall.name, args: functionCall.args || {}, ...preview(out) });
      responses.push({ functionResponse: { name: functionCall.name, response: out.error ? { error: out.error } : { result: out.result } } });
    }
    contents.push({ role: "user", parts: responses });
  }
  return { answer: "That took more steps than this demo allows. Try a more specific question.", trace };
}

export default {
  async fetch(request, env) {
    const cors = corsHeaders(request, env);
    const url = new URL(request.url);
    if (request.method === "OPTIONS") return new Response(null, { status: cors ? 204 : 403, headers: cors || {} });
    if (url.pathname === "/health") return json({ ok: true }, 200, cors || {});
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

    try {
      return json(await runAgent(env, body.client, body.messages), 200, cors);
    } catch (e) {
      console.error(e);
      return json({ error: "The demo agent is busy right now. Please try again shortly." }, 502, cors);
    }
  },
};
