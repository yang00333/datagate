# datagate

**The MCP layer that delivers trusted data to AI agents, with per-client access control.**

Data teams already know how to deliver data to clients: files, shares, warehouse grants.
Now clients want their AI agents to read that data directly. datagate is an
[MCP](https://modelcontextprotocol.io) server that sits in front of your data and
gives each client's agent exactly the datasets and columns that client is entitled to.
Nothing more.

- **One catalog, many clients.** A single YAML file describes your datasets and who can see what.
- **Column-level grants.** Client A sees regional yields; client B also sees farm IDs.
- **Agent-friendly metadata.** Column meanings, freshness, row counts and sample rows,
  so the agent understands the data before querying it.
- **Quality evidence for agents.** `get_data_quality` reads the pipeline's own run report: when the data
  was validated, which checks passed, and how many rows were held back and why.
- **Read-only by design.** Agents ask structured questions (filters, group-by, aggregates); datagate checks
  every column against the client's grants and builds the SQL itself. Agents never send raw SQL.
- **Unknown and forbidden look the same.** A client can't tell whether a dataset it isn't granted exists.

> Live demo: https://yang00333.github.io/datagate (talk to an agent connected to datagate, no install)
>
> Status: early (v0.1). Works with SQLite and DuckDB. Tools: `list_datasets`, `describe_dataset`, `get_data_quality`, `query`.

The demo serves real outputs from two [Data-to-AI Foundations](https://github.com/yang00333/data-to-ai-foundations)
pipeline runs: **agriculture** (fish-pond water quality) and **manufacturing** (semiconductor test planning),
to four clients with different grants.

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

## Tools exposed to agents

| Tool | What it returns |
|---|---|
| `list_datasets()` | Datasets this client can access, with description and freshness |
| `describe_dataset(dataset, sample_rows=5)` | Allowed columns with types and meanings, row count, up to 20 sample rows |
| `get_data_quality(dataset)` | Validation time, checks passed or failed, rows held back and why |
| `query(dataset, select, where, group_by, aggregate, order_by, limit)` | Read-only filters and aggregates over granted columns, up to 100 rows |

## Roadmap

- [x] `query` tool: read-only, structured filters and aggregates, row limits
- [x] Live demo agent on the web page, no install ([worker/](worker/README.md))
- [ ] Query log per client (who asked what, when), the basis for usage reporting and billing
- [ ] Generate `catalog.yaml` straight from a Data-to-AI Foundations run
- [ ] `get_usage` tool
- [ ] Streamable HTTP transport: one server, many clients by API key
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
