# datagate demo agent

A small Cloudflare Worker that powers the "talk to an agent" box on
[yang00333.github.io/datagate](https://yang00333.github.io/datagate). Visitors need no install
and no API key: the worker holds a Gemini key as a secret, runs the agent loop, and executes
datagate's tools (`docs/gate.js`, the same access rules as the Python server) on the demo data.

```
page ──POST /chat {client, messages}──▶ worker ──▶ Gemini (function calling)
                                          │  ▲
                                          ▼  │ tool results
                                   datagate rules on demo data
```

## Safety limits built in

- The API key lives only in the worker's secrets. It is never sent to the browser.
- Only the GitHub page (and `localhost:8000` for testing) may call it (`ALLOWED_ORIGINS`).
- 600 characters per message, 12 messages per conversation, 6 model calls per question, 800 output tokens.
- 10 questions per minute per visitor IP (`LIMITER` binding, when configured).
- The agent can only see the demo data, through the same entitlements as each demo client.

Also set a **spending limit or budget alert** on the Google project that owns the key.

## Why the Worker is pinned to a US region

`wrangler.toml` sets `[placement] region = "gcp:us-east4"`. Cloudflare normally runs a Worker in the data center
nearest the visitor, and visitors from mainland China usually land in Hong Kong, where the Gemini API answers
`400 User location is not supported for the API use`. Pinning the Worker near a US region keeps every Gemini
call coming from a supported location. (Dashboard deploys: set the same under *Settings → Runtime → Placement*.)

## Deploy option A: from your phone or browser (no tools)

1. Create a Gemini API key at [aistudio.google.com](https://aistudio.google.com) → *Get API key*.
2. In the [Cloudflare dashboard](https://dash.cloudflare.com): *Workers & Pages* → *Create* →
   *Create Worker* → name it `datagate-demo-agent` → *Deploy*.
3. *Edit code*, delete everything, paste the contents of `worker/dist/datagate-demo-agent.js`, *Deploy*.
4. *Settings* → *Variables and Secrets* → add a **Secret** named `GEMINI_API_KEY` with your key.
5. Copy the worker URL (like `https://datagate-demo-agent.<you>.workers.dev`) and check
   `<url>/health` shows `{"ok":true}`.
6. In `docs/index.html`, put the URL in `<meta name="datagate-agent-url" content="...">` and push.

Optional: under *Settings* add variables `MODEL` (default `gemini-3.1-flash-lite`) and
`ALLOWED_ORIGINS`, and a rate-limiting binding named `LIMITER`.

## Deploy option B: with wrangler

```bash
cd worker
npx wrangler login
npx wrangler secret put GEMINI_API_KEY
npx wrangler deploy
```

`wrangler.toml` already sets the model, allowed origins and the rate limit.

## After changing the demo data or tools

```bash
python examples/make_demo_data.py
python scripts/build_site_data.py   # docs/demo-data.json
python scripts/bundle_worker.py     # worker/dist/datagate-demo-agent.js
node worker/test.mjs                # offline tests with a fake model
```


## Owner dashboard (`/admin`)

A private page on the Worker itself, for you only: every question and health check from the last
14 days, with failure rate, answer times, where visitors came from, and each Gemini call on a
timeline (model, status, seconds, tools asked for, error text).

One-time setup, in this folder:

1. `npx wrangler secret put ADMIN_TOKEN` and type a password you'll remember.
2. `npx wrangler kv namespace create LOGS`. It prints an `id`. In `wrangler.toml`, paste it into the
   `[[kv_namespaces]]` block and remove the `#` signs on those three lines.
3. `npx wrangler deploy`

Open `https://<your worker>.workers.dev/admin` and enter the password. History starts from the
first request after the deploy. It stores each visitor's question (first 300 characters) so you can
see what failed; nothing else about the visitor except country.

The page loads for anyone who finds the URL, but shows nothing without the password, and the data
endpoints refuse every request without it. Free-tier storage allows 1,000 writes a day, far more
than the demo's rate limit lets through.

Live view without the dashboard: `npx wrangler tail --format pretty` prints one JSON line per Gemini
call and per request while you watch.
