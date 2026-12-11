# datagate

**The MCP layer that delivers trusted data to AI agents, with per-client access control.**

Data teams already know how to deliver data to clients: files, shares, warehouse grants.
Now clients want their AI agents to read that data directly. datagate is an
[MCP](https://modelcontextprotocol.io) server that sits in front of your data and
gives each client's agent exactly the datasets, columns and rows that client is entitled to.
Nothing more.

- **One catalog, many clients.** A single YAML file describes your datasets and who can see what.
- **Column- and row-level grants.** Client A sees regional yields; client B also sees farm IDs, but only for its own farms.
- **A light ontology.** The catalog names the business object behind each dataset, how objects link
  (a reading belongs to a pond, a pond to a farm), and metrics defined once. Agents read linked columns
  as `pond.farm.region` and use shared metrics; datagate joins only along declared links.
- **Agent-friendly metadata.** Column meanings, freshness, row counts and sample rows,
  so the agent understands the data before querying it.
- **Quality evidence for agents.** `get_data_quality` reads the pipeline's own run report: when the data
  was validated, which checks passed, and how many rows were held back and why.
- **Read-only by design.** Agents ask structured questions (filters, group-by, aggregates); datagate checks
  every column against the client's grants and builds the SQL itself. Agents never send raw SQL.
- **Unknown and forbidden look the same.** A client can't tell whether a dataset it isn't granted exists.

> Live demo: https://yang00333.github.io/datagate (talk to an agent connected to datagate, no install)
>
> Status: early (v0.1). Works with SQLite and DuckDB. Tools: `list_datasets`, `describe_dataset`, `describe_ontology`, `get_data_quality`, `query`.

The demo serves real outputs from two [Data-to-AI Foundations](https://github.com/yang00333/data-to-ai-foundations)
pipeline runs: **agriculture** (fish-pond water quality) and **manufacturing** (semiconductor test planning),
to four clients with different grants. Small reference tables (farms, ponds, products) give the ontology something to
link to: the materials supplier only sees the products it supplies, and the feed supplier can't see who owns the farm.

## Quick start (5 minutes)

```bash
git clone https://github.com/yang00333/datagate && cd datagate
pip install -e ".[dev]"
python examples/make_demo_data.py          # builds examples/demo.sqlite
DATAGATE_API_KEY=demo_test_ops_key datagate serve --catalog examples/catalog.yaml
```

### Use it from Claude Desktop

Add this to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "datagate": {
      "command": "datagate",
      "args": ["serve", "--catalog", "/absolute/path/to/examples/catalog.yaml"],
      "env": { "DATAGATE_API_KEY": "demo_test_ops_key" }
    }
  }
}
```

Then ask: *"Can I trust the test capacity plan? Which days are we short of tester hours?"*
Try `demo_materials_supplier_key` to see a client that can't see tester capacity, or
`demo_feed_partner_key` / `demo_pond_ops_key` for the agriculture side.

## Serve many clients over HTTP (remote MCP)

One process can serve every client in the catalog. Each request sends the client's key, and the key
decides what that request can see:

```bash
datagate serve --http --catalog examples/catalog.yaml --port 8000 --audit-log audit.jsonl
# MCP endpoint: http://127.0.0.1:8000/mcp     health check: /health
```

Clients connect with `Authorization: Bearer <their key>`. For example, in an MCP client that accepts
headers (Cursor's `mcp.json`, Claude Code's `--header` option):

```json
{"mcpServers": {"datagate": {"url": "https://data.example.com/mcp",
                              "headers": {"Authorization": "Bearer dg_..."}}}}
```

- Missing or unknown keys get `401` before any MCP code runs.
- Behind a public host name, pass `--host 0.0.0.0 --allowed-host data.example.com` and put it behind HTTPS
  (a reverse proxy or a platform that terminates TLS). Requests with any other `Host` header are refused.
- `--audit-log` (also works with stdio) appends one JSON line per tool call: time, client, tool, arguments,
  success or the error, rows returned, and milliseconds. It's the record of who asked what, and the basis
  for usage reports.

## The catalog

```yaml
backend:
  type: duckdb            # or sqlite
  path: warehouse.duckdb  # relative to this file

datasets:
  crop_yields:
    description: Monthly crop yield per farm and region.
    freshness: monthly
    quality:                     # optional: a pipeline run report
      report: runs/latest/run_report.json
      profile: analytics_dashboard
    columns:
      month:      { type: date,  description: First day of the month }
      farm_id:    { type: text,  description: Internal farm identifier }
      yield_t_ha: { type: float, description: Tonnes per hectare }

clients:
  acme_foods:
    api_key_sha256: <output of `datagate new-key`>
    datasets:
      crop_yields:
        columns: [month, yield_t_ha]   # omit farm_id
```

Create a client key with `datagate new-key`. Give the key to the client and put only the hash in the catalog.

## The ontology: objects, links, metrics, row-level access

All optional, all in the same catalog file, all checked when the server starts.

```yaml
datasets:
  crop_yields:
    object: Harvest            # the business thing one row describes
    ...
  farms:
    object: Farm
    columns:
      farm_id:  { type: text, description: Farm identifier }
      region:   { type: text, description: Province }
      buyer_id: { type: text, description: Company buying this farm's crop }

links:                         # many-to-one: crop_yields.farm_id points at farms.farm_id
  - { name: farm, from: crop_yields.farm_id, to: farms.farm_id, description: The farm that harvested }

metrics:                       # defined once, so every agent computes them the same way
  avg_yield:
    dataset: crop_yields
    fn: avg                    # count, sum, avg, min, max
    column: yield_t_ha
    where: [{ column: yield_t_ha, op: ">", value: 0 }]   # optional

clients:
  acme_foods:
    datasets:
      crop_yields:
        columns: [month, farm_id, yield_t_ha]
        rows: { via: farm, column: buyer_id, op: "=", value: ACME }   # only harvests from farms ACME buys from
      farms:
        columns: [farm_id, region]
        rows: { column: buyer_id, op: "=", value: ACME }
```

What agents get:

- `describe_ontology()` lists the objects, links and metrics **this client** can use. A link only shows when the
  client is granted both ends and both join columns; a metric only shows when the client may see every column it uses.
- In `query`, a linked column is written `<link>.<column>` and links chain: `farm.region`, `pond.farm.region`.
  datagate turns that into a `LEFT JOIN` along the declared link; agents still never write SQL.
- A metric is used as `aggregate: [{"metric": "avg_yield"}]`, and its result is named after the metric.
- Row rules are added to every query, sample and row count. A rule can follow links (`via`), and the joined
  object's own rules apply too: if a client may see a harvest but not the farm, the farm's columns come back empty.
  The rule's column doesn't have to be one the client can read, and its details are never shown to the agent.

## Tools exposed to agents

| Tool | What it returns |
|---|---|
| `list_datasets()` | Datasets this client can access, with description and freshness |
| `describe_dataset(dataset, sample_rows=5)` | Allowed columns with types and meanings, row count, up to 20 sample rows, plus the dataset's links and metrics |
| `describe_ontology()` | The business objects this client can see, the links between them, and the shared metric definitions |
| `get_data_quality(dataset)` | Validation time, checks passed or failed, rows held back and why |
| `query(dataset, select, where, group_by, aggregate, having, order_by, limit)` | Read-only filters and aggregates over granted columns and rows, linked columns and metrics, up to 100 rows |

`query` in more detail:

- **Filters** (`where`, all must match): `=  !=  >  >=  <  <=`, `in` / `not_in` (a list of up to 100 values),
  `between` (`[low, high]`), `contains` (case-insensitive, text columns), `is_null` (`true` / `false`).
  List values can also be passed as `values`.
- **Time grouping**: group a date or timestamp column by `hour`, `day`, `week` (starting Monday), `month` or `year`,
  as `{"column": "ts", "bucket": "day"}` or the short form `"ts:day"`. The result column is named `ts_day`.
- **Totals**: `aggregate` with `count/sum/avg/min/max` or a catalog metric (`{"metric": "total_feed_kg"}`).
- **Filtering on totals** (`having`): `[{"column": "short_capacity_days", "op": ">", "value": 3}]`.

```json
{"dataset": "test_capacity_plan", "group_by": ["ts:week", "product.product_family"],
 "aggregate": [{"metric": "short_capacity_days"}],
 "having": [{"column": "short_capacity_days", "op": ">=", "value": 2}],
 "order_by": {"column": "short_capacity_days", "desc": true}}
```

## Roadmap

- [x] `query` tool: read-only, structured filters and aggregates, row limits
- [x] Live demo agent on the web page, no install ([worker/](worker/README.md))
- [x] Light ontology: objects, links (safe joins), shared metrics, row-level access that follows links
- [x] Time grouping (hour/day/week/month/year), `in` / `between` / `contains` / `is_null` filters, `having`
- [ ] Column tags (`public`, `sensitive`) and grants by tag
- [ ] Masking rules for sensitive columns
- [x] Query log per client (who asked what, when): `--audit-log`
- [x] Streamable HTTP transport: one server, many clients by API key
- [ ] Generate `catalog.yaml` straight from a Data-to-AI Foundations run
- [ ] `get_usage` tool
- [ ] Parquet/S3 sources, Snowflake and Databricks backends

## Development

```bash
pip install -e ".[dev]"
pytest
# after changing the example catalog or data, refresh the web demo:
python examples/make_demo_data.py && python scripts/build_site_data.py && python scripts/bundle_worker.py
node worker/test.mjs   # demo agent worker, offline with a fake model
```

MIT licensed.
