"""The core: what one client is allowed to see. Pure Python, no MCP, so it is easy to test."""

from __future__ import annotations

import datetime as _dt
import decimal
from typing import Any

from .backends import Backend
from .catalog import Catalog, Client
from .quality import summarize
from .query import Context, QueryError, build_sql

MAX_SAMPLE_ROWS = 20


__all__ = ["Gate", "NotFound", "QueryError"]


class NotFound(LookupError):
    """Dataset does not exist OR the client is not entitled to it (we never say which)."""


def _jsonable(value: Any) -> Any:
    if isinstance(value, (_dt.date, _dt.datetime, _dt.time)):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        value = float(value)
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    return value


class Gate:
    def __init__(self, catalog: Catalog, client: Client, backend: Backend):
        self.catalog = catalog
        self.client = client
        self.backend = backend
        self.ctx = Context(catalog, client)

    def _allowed_columns(self, dataset: str) -> tuple[str, ...]:
        if dataset not in self.client.entitlements or dataset not in self.catalog.datasets:
            raise NotFound(f"No dataset named '{dataset}' is available to you.")
        return self.client.entitlements[dataset]

    def list_datasets(self) -> list[dict[str, Any]]:
        out = []
        for name in self.client.entitlements:
            ds = self.catalog.datasets[name]
            out.append({
                "name": name,
                "description": ds.description,
                "freshness": ds.freshness,
                "has_quality_report": ds.quality is not None,
            })
        return out

    def _run(self, dataset: str, spec: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
        """Build and run a query as this client (grants and row rules applied)."""
        allowed = self._allowed_columns(dataset)
        sql, params, limit, _ = build_sql(spec, self.catalog.datasets[dataset], allowed, self.ctx)
        return self.backend.run(sql, params), limit

    def _row_access(self, dataset: str) -> str:
        return "only the rows you are entitled to" if self.client.row_rules.get(dataset) else "all rows"

    def describe_dataset(self, dataset: str, sample_rows: int = 5) -> dict[str, Any]:
        allowed = self._allowed_columns(dataset)
        ds = self.catalog.datasets[dataset]
        n = max(0, min(int(sample_rows), MAX_SAMPLE_ROWS))
        rows = self._run(dataset, {"select": list(allowed), "limit": n})[0][:n] if n else []
        count = self._run(dataset, {"aggregate": [{"fn": "count"}]})[0][0]["count"]
        out = {
            "name": dataset,
            "description": ds.description,
            "freshness": ds.freshness,
            "row_count": int(count),
            "columns": [
                {"name": c, "type": ds.columns[c].type, "description": ds.columns[c].description}
                for c in allowed
            ],
            "sample_rows": [{k: _jsonable(v) for k, v in r.items()} for r in rows],
        }
        if ds.object:
            out["object"] = ds.object
        links = self.catalog.visible_links(self.client, dataset)
        if links:
            out["links"] = [{"name": l.name, "to": l.target, "description": l.description,
                             "use_as": f"{l.name}.<column>"} for l in links]
        metrics = self.catalog.visible_metrics(self.client, dataset)
        if metrics:
            out["metrics"] = [{"name": m.name, "description": m.description} for m in metrics]
        if self.client.row_rules.get(dataset):
            out["row_access"] = self._row_access(dataset)
        return out

    def describe_ontology(self) -> dict[str, Any]:
        """The business objects this client can see, how they connect, and the shared metrics."""
        names = list(self.client.entitlements)
        return {
            "objects": [{"object": self.catalog.datasets[n].object or n, "dataset": n,
                         "description": self.catalog.datasets[n].description,
                         "row_access": self._row_access(n)} for n in names],
            "links": [{"name": l.name, "from": l.source, "to": l.target,
                       "from_object": self.catalog.datasets[l.source].object or l.source,
                       "to_object": self.catalog.datasets[l.target].object or l.target,
                       "joins_on": f"{l.source}.{l.source_column} = {l.target}.{l.target_column}",
                       "description": l.description}
                      for n in names for l in self.catalog.visible_links(self.client, n)],
            "metrics": [{"name": m.name, "dataset": m.dataset, "description": m.description,
                         "definition": m.definition()}
                        for n in names for m in self.catalog.visible_metrics(self.client, n)],
            "how_to_use": ("In query, read a linked object's column as <link>.<column> (for example "
                           "pond.species; links chain, like pond.farm.region). Use a metric with "
                           "aggregate: [{\"metric\": \"<name>\"}]. Results only cover rows you are "
                           "entitled to; say so when you report totals."),
        }

    def get_data_quality(self, dataset: str) -> dict[str, Any]:
        self._allowed_columns(dataset)  # same entitlement check as every other tool
        ds = self.catalog.datasets[dataset]
        if ds.quality is None:
            return {"name": dataset, "status": "unknown", "note": "No quality report is configured."}
        return {"name": dataset, **summarize(ds.quality)}

    def query(self, dataset: str, **spec: Any) -> dict[str, Any]:
        rows, limit = self._run(dataset, spec)
        return {
            "dataset": dataset,
            "rows": [{k: _jsonable(v) for k, v in r.items()} for r in rows[:limit]],
            "row_count": min(len(rows), limit),
            "truncated": len(rows) > limit,
        }
