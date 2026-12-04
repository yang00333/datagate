# datagate

**Deliver datasets to AI agents, with per-client access control.**

Data teams already know how to deliver data to clients: files, shares, warehouse grants.
Now clients want their AI agents to read that data directly. datagate is an
[MCP](https://modelcontextprotocol.io) server that sits in front of your data and
gives each client's agent exactly the datasets and columns that client is entitled to.
Nothing more.

- **One catalog, many clients.** A single YAML file describes your datasets and who can see what.
- **Column-level grants.** Client A sees regional yields; client B also sees farm IDs.
- **Agent-friendly metadata.** Column meanings, freshness, row counts and sample rows,
  so the agent understands the data before querying it.
- **Read-only by design.** datagate builds every SQL statement itself; agents never send raw SQL (yet).
- **Unknown and forbidden look the same.** A client can't tell whether a dataset it isn't granted exists.

> Live demo: https://yang00333.github.io/datagate
>
> Status: early (v0.1). Works with SQLite and DuckDB. Tools: `list_datasets`, `describe_dataset`.

## Quick start (5 minutes)

```bash
git clone https://github.com/yang00333/datagate && cd datagate
pip install -e ".[dev]"
python examples/make_demo_data.py          # builds examples/demo.sqlite
DATAGATE_API_KEY=demo_acme_key datagate serve --catalog examples/catalog.yaml
```

### Use it from Claude Desktop

Add this to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "datagate": {
      "command": "datagate",
      "args": ["serve", "--catalog", "/absolute/path/to/examples/catalog.yaml"],
      "env": { "DATAGATE_API_KEY": "demo_acme_key" }
    }
  }
}
```

Then ask: *"What datasets do I have? Describe crop_yields."* Try the same with
`demo_greenfield_key` to see a client with fewer grants.

## The catalog

```yaml
backend:
  type: duckdb            # or sqlite
  path: warehouse.duckdb  # relative to this file

datasets:
  crop_yields:
    description: Monthly crop yield per farm and region.
    freshness: monthly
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

## Roadmap

- [ ] `query` tool: read-only, structured filters and aggregates, row limits
- [ ] Query log per client (who asked what, when), the basis for usage reporting and billing
- [ ] `get_usage` tool
- [ ] Streamable HTTP transport: one server, many clients by API key
- [ ] Parquet/S3 sources, Snowflake and Databricks backends

## Development

```bash
pip install -e ".[dev]"
pytest
```

MIT licensed.
