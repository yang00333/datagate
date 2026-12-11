"""MCP server: exposes the Gate's methods as agent tools.

Over stdio each agent launches its own server process with its own API key, so one process is
one client. datagate/http.py serves many clients from one process over Streamable HTTP, with
one of these servers per client.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .backends import open_backend
from .catalog import Catalog
from .gate import Gate, NotFound, QueryError

INSTRUCTIONS = (
    "datagate gives you read-only access to curated datasets. "
    "Call list_datasets first, then describe_dataset to see columns and sample rows. "
    "Call describe_ontology to see how the business objects connect (links) and which shared "
    "metrics are defined; prefer a defined metric over computing your own. "
    "Use query to filter, group and aggregate; never guess numbers. "
    "Call get_data_quality before relying on a dataset, and mention any failed checks or "
    "held-back rows to the user."
)


class AuthError(PermissionError):
    pass


def build_gate(catalog: Catalog, api_key: str | None) -> Gate:
    if not api_key:
        raise AuthError("Set DATAGATE_API_KEY to the key you were given.")
    client = catalog.client_for_key(api_key)
    if client is None:
        raise AuthError("DATAGATE_API_KEY does not match any client in the catalog.")
    return Gate(catalog, client, open_backend(catalog.backend))


class AuditLog:
    """Append one JSON line per tool call: who asked what, when, and what came back."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def __call__(self, record: dict[str, Any]) -> None:
        line = json.dumps(record, default=str, ensure_ascii=False)
        with self._lock, self.path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")


class _AuditedGate:
    """Wraps a Gate so every tool call is recorded, including refusals."""

    TOOLS = ("list_datasets", "describe_dataset", "describe_ontology", "get_data_quality", "query")

    def __init__(self, gate: Gate, audit: Callable[[dict[str, Any]], None]):
        self._gate, self._audit = gate, audit

    def __getattr__(self, name: str) -> Any:
        target = getattr(self._gate, name)
        if name not in self.TOOLS:
            return target

        def call(*args: Any, **kwargs: Any) -> Any:
            started = time.perf_counter()
            record: dict[str, Any] = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                      "client": self._gate.client.name, "tool": name}
            if args:
                record["dataset"] = args[0]
            if len(args) > 1:
                record["sample_rows"] = args[1]
            if kwargs:
                record["args"] = kwargs
            try:
                result = target(*args, **kwargs)
            except Exception as exc:
                record.update(ok=False, error=str(exc), ms=round((time.perf_counter() - started) * 1000, 1))
                self._audit(record)
                raise
            record.update(ok=True, ms=round((time.perf_counter() - started) * 1000, 1))
            if name == "query":
                record.update(rows=result["row_count"], truncated=result["truncated"])
            self._audit(record)
            return result

        return call


def build_server(gate: Gate, audit: Callable[[dict[str, Any]], None] | None = None) -> MCPServer:
    server = MCPServer(name="datagate", instructions=INSTRUCTIONS)
    if audit is not None:
        gate = _AuditedGate(gate, audit)  # type: ignore[assignment]

    @server.tool()
    def list_datasets() -> list[dict[str, Any]]:
        """List the datasets you can access, with a short description and update frequency."""
        return gate.list_datasets()

    @server.tool()
    def describe_dataset(dataset: str, sample_rows: int = 5) -> dict[str, Any]:
        """Show a dataset's columns (name, type, meaning), row count, and a few sample rows.

        Args:
            dataset: dataset name from list_datasets
            sample_rows: how many example rows to include (0-20)
        """
        try:
            return gate.describe_dataset(dataset, sample_rows)
        except NotFound as exc:
            # ToolError messages reach the agent; other exceptions are hidden as crashes
            raise ToolError(str(exc)) from None

    @server.tool()
    def describe_ontology() -> dict[str, Any]:
        """The business objects you can see (Pond, Product, ...), the links between them, and the
        shared metric definitions. Read linked columns in query as <link>.<column>, e.g. pond.species."""
        return gate.describe_ontology()

    @server.tool()
    def get_data_quality(dataset: str) -> dict[str, Any]:
        """How far to trust a dataset: when it was last validated, which checks passed,
        and how many rows were held back and why.

        Args:
            dataset: dataset name from list_datasets
        """
        try:
            return gate.get_data_quality(dataset)
        except NotFound as exc:
            raise ToolError(str(exc)) from None

    @server.tool()
    def query(
        dataset: str,
        select: list[str] | None = None,
        where: list[dict[str, Any]] | None = None,
        group_by: list[str] | None = None,
        aggregate: list[dict[str, Any]] | None = None,
        having: list[dict[str, Any]] | None = None,
        order_by: dict[str, Any] | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        """Read-only question over one dataset, without SQL. Only your granted columns and rows are usable.
        Columns of linked objects are written <link>.<column>, e.g. "pond.species" (see describe_ontology).

        Args:
            dataset: dataset name from list_datasets
            select: columns to return (omit for all; not used with group_by/aggregate)
            where: filters, all must match, e.g. [{"column": "pond_id", "op": "=", "value": "P1"}].
                Operators: = != > >= < <=, in / not_in (value is a list), between (value is [low, high]),
                contains (text columns), is_null (value true or false)
            group_by: columns to group by, e.g. ["pond_id"] or ["product.product_family"]. Group a date or
                timestamp by time with "column:bucket", e.g. "ts:day" (hour, day, week, month, year); the result
                column is named like "ts_day"
            aggregate: e.g. [{"fn": "min", "column": "do_mg_l"}, {"fn": "count"}, {"metric": "total_feed_kg"}].
                fn is count, sum, avg, min or max; results are named like "min_do_mg_l" or "count";
                a metric's result is named after the metric
            having: filters on aggregate results, e.g. [{"column": "count", "op": ">", "value": 3}]
            order_by: e.g. {"column": "min_do_mg_l", "desc": false}
            limit: max rows to return (1-100, default 50)
        """
        spec = {"select": select, "where": where, "group_by": group_by,
                "aggregate": aggregate, "having": having, "order_by": order_by, "limit": limit}
        try:
            return gate.query(dataset, **{k: v for k, v in spec.items() if v is not None})
        except (NotFound, QueryError) as exc:
            raise ToolError(str(exc)) from None

    return server
