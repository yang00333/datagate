# Handoff: add a remote MCP endpoint to the demo Worker

## Goal

Anyone can paste a URL into Claude (or any MCP client) and use datagate over **real MCP**, with no
install. Each demo client gets its own URL, so people can see the access rules for themselves:

```
https://datagate-demo-agent.yannie00333.workers.dev/mcp/pond_ops
https://datagate-demo-agent.yannie00333.workers.dev/mcp/feed_partner
https://datagate-demo-agent.yannie00333.workers.dev/mcp/test_ops
https://datagate-demo-agent.yannie00333.workers.dev/mcp/materials_supplier
```

The existing `/chat` agent (Gemini) and `/health` must keep working unchanged.

## Where things are today

| Path | What it is |
|---|---|
| `datagate/` | Python MCP server (stdio). The real product. Uses `mcp` **v2** (`from mcp.server.mcpserver import MCPServer`; FastMCP was renamed). Tools: `list_datasets`, `describe_dataset`, `get_data_quality`, `query`. |
| `docs/gate.js` | The same access rules in JavaScript. Exports `Gate`, `TOOLS` (JSON Schema for the 4 tools), `NotFound`, `QueryError`. `new Gate(demo, "demo_<client>_key").call(tool, args)` returns `{result}` or `{error}`. |
| `docs/demo-data.json` | Demo catalog + all rows (282 rows), built by `scripts/build_site_data.py`. |
| `worker/src/index.js` | Cloudflare Worker: `POST /chat` runs a Gemini agent loop over `gate.js`; `GET /health`. CORS locked to `ALLOWED_ORIGINS`; optional `LIMITER` rate-limit binding. |
| `worker/wrangler.toml` | Worker name `datagate-demo-agent`, model var, rate limit. Secret `GEMINI_API_KEY` is already set in Cloudflare. |
| `worker/test.mjs` | Offline worker tests (fake Gemini). Run `node worker/test.mjs`. |
| `scripts/bundle_worker.py` | Builds `worker/dist/datagate-demo-agent.js`, a single-file version for pasting into the dashboard. |
| `tests/test_js_parity.py` | Keeps `gate.js` and the Python gate giving identical results. |

The Worker is deployed from Yang's Mac with `cd worker && npx wrangler deploy` (not from the GitHub integration, which failed).

## What to build

1. **`/mcp/<client>` route in the same Worker**, using MCP **Streamable HTTP**, stateless.
   - Cloudflare's supported way is `createMcpHandler` from the `agents` package plus the official MCP SDK
     (`@modelcontextprotocol/...`). **Check the current Cloudflare docs before writing code**: the import paths
     changed with MCP SDK v2 (e.g. `agents/mcp/server` + `@modelcontextprotocol/server`). Docs:
     https://developers.cloudflare.com/agents/model-context-protocol/guides/remote-mcp-server/
   - Map `<client>` to `demo_<client>_key`; unknown client returns 404. No OAuth: this is a public, read-only demo.
   - Register the 4 tools from `TOOLS` in `docs/gate.js`, and implement each by calling `gate.call(name, args)`.
     Return the result as JSON text content. Return `{error}` as an MCP tool error (`isError: true`) with the message,
     so agents see "No dataset named …" / "Unknown column …".
   - Server instructions: same as the Python server (call list_datasets, then describe_dataset; use query, never guess;
     call get_data_quality before relying on data and mention failed checks or held-back rows).
   - Keep `/chat`, `/health`, CORS and validation exactly as they are. `/mcp` should not require the page origin
     (MCP clients aren't browsers), but should go through the `LIMITER` rate limit when configured.

2. **Add `package.json` in `worker/`** with the MCP dependencies (the Worker has none today). Keep `docs/gate.js`
   dependency-free so the web page can still import it directly.

3. **Tests**: extend `worker/test.mjs` (or add a test) that POSTs MCP JSON-RPC to `/mcp/materials_supplier`:
   `initialize` → `tools/list` returns 4 tools → `tools/call query` with `select: ["tester_hours"]` returns an error
   mentioning "Unknown column" → `tools/call query` on a granted column succeeds. Keep the existing tests passing,
   plus `pytest` at the repo root.

4. **Single-file build**: `scripts/bundle_worker.py` only inlines `gate.js` + data and won't handle npm packages.
   Either switch it to `npx wrangler deploy --dry-run --outdir worker/dist` (wrangler bundles everything) or drop the
   dashboard-paste option and say so in `worker/README.md`.

5. **Docs**:
   - `worker/README.md`: document the `/mcp/<client>` URLs and how to add one in Claude
     (Settings → Connectors → Add custom connector → paste URL) and test with `npx @modelcontextprotocol/inspector`.
   - Root `README.md`: add a "Use it from Claude, no install" section with the four URLs.
   - `docs/index.html`: add a short "Use it in your own AI" section with the four URLs and a copy button.
     Match the current design (Archivo Black headings, DM Sans body, amber `#c2410c`, see the CSS variables at the top).
     Don't use ALL-CAPS labels or arrows in button text.

## Done when

- [ ] `npx @modelcontextprotocol/inspector` connects to the deployed `/mcp/test_ops` and lists 4 tools
- [ ] In Claude, a connector for `/mcp/materials_supplier` can query material coverage but is refused tester hours
- [ ] `/chat` on the live page still answers
- [ ] `node worker/test.mjs` and `pytest` pass
- [ ] README, worker README and page updated; commits pushed to `main`

## Watch out for

- MCP SDK v2 and Cloudflare's `agents` package both changed APIs in 2026; follow the docs, not older tutorials.
- `worker/src/index.js` imports JSON with `with { type: "json" }`, which works in Node 22 and wrangler.
- Free Workers allow 10 ms of CPU per request; `gate.js` queries over 282 rows are well under that.
- Don't put any API key in the page or the repo. `GEMINI_API_KEY` stays a Cloudflare secret.

## Also open (small)

In the Data-to-AI Foundations repo, the semiconductor `planning_dashboard` profile description says an inventory
snapshot may stand in for "up to three missing days", but `configs/semiconductor_test.toml` sets `fill_limit = 1`
("one missing day, not more"). One of them is wrong, and the run report agents read inherits it.
