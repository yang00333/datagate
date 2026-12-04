"""The core: what one client is allowed to see. Pure Python, no MCP, so it is easy to test."""

from __future__ import annotations

import datetime as _dt
import decimal
from typing import Any

from .backends import Backend
from .catalog import Catalog, Client
from .quality import summarize
from .query import QueryError, build_sql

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

    def describe_dataset(self, dataset: str, sample_rows: int = 5) -> dict[str, Any]:
        allowed = self._allowed_columns(dataset)
        ds = self.catalog.datasets[dataset]
        n = max(0, min(int(sample_rows), MAX_SAMPLE_ROWS))
        rows = self.backend.sample(ds.table, allowed, n) if n else []
        return {
            "name": dataset,
            "description": ds.description,
            "freshness": ds.freshness,
            "row_count": self.backend.row_count(ds.table),
            "columns": [
                {"name": c, "type": ds.columns[c].type, "description": ds.columns[c].description}
                for c in allowed
            ],
            "sample_rows": [{k: _jsonable(v) for k, v in r.items()} for r in rows],
        }

    def get_data_quality(self, dataset: str) -> dict[str, Any]:
        self._allowed_columns(dataset)  # same entitlement check as every other tool
        ds = self.catalog.datasets[dataset]
        if ds.quality is None:
            return {"name": dataset, "status": "unknown", "note": "No quality report is configured."}
        return {"name": dataset, **summarize(ds.quality)}

    def query(self, dataset: str, **spec: Any) -> dict[str, Any]:
        allowed = self._allowed_columns(dataset)
        ds = self.catalog.datasets[dataset]
        sql, params, limit, _ = build_sql(spec, ds, allowed)
        rows = self.backend.run(sql, params)
        return {
            "dataset": dataset,
            "rows": [{k: _jsonable(v) for k, v in r.items()} for r in rows[:limit]],
            "row_count": min(len(rows), limit),
            "truncated": len(rows) > limit,
        }
