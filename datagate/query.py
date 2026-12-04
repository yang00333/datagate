"""The `query` tool: structured, read-only questions an agent can ask without writing SQL.

Agents send a small JSON spec (filters, group-by, aggregates, order, limit). datagate checks
every column against the client's grants and builds the SQL itself, with values bound as
parameters, so a client can never reach a column or table it isn't entitled to.

The same spec is implemented in JavaScript in docs/gate.js for the web demo; tests keep the two
in step.
"""

from __future__ import annotations

from typing import Any

from .backends import quote_ident
from .catalog import Dataset

OPS = {"=": "=", "!=": "<>", ">": ">", ">=": ">=", "<": "<", "<=": "<="}
FUNCS = ("count", "sum", "avg", "min", "max")
DEFAULT_LIMIT = 50
MAX_LIMIT = 100
NUMERIC_TYPES = {"float", "int", "integer", "double", "number", "decimal"}


class QueryError(ValueError):
    """The query spec is invalid. The message is safe to show to the agent."""


def _col(name: Any, allowed: tuple[str, ...]) -> str:
    if not isinstance(name, str) or name not in allowed:
        raise QueryError(f"Unknown column '{name}'. Call describe_dataset to see the columns you can use.")
    return name


def _value(value: Any, column: str, ds: Dataset) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    if ds.columns[column].type.lower() in NUMERIC_TYPES and isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            raise QueryError(f"Column '{column}' is numeric; '{value}' is not a number.") from None
    if value is not None and not isinstance(value, (str, int, float)):
        raise QueryError(f"Filter value for '{column}' must be a string, number or boolean.")
    return value


def alias(fn: str, column: str | None) -> str:
    return "count" if fn == "count" and not column else f"{fn}_{column}"


def build_sql(spec: dict[str, Any], ds: Dataset, allowed: tuple[str, ...]) -> tuple[str, list[Any], int, list[str]]:
    """Return (sql, params, limit, output_columns). Raises QueryError on a bad spec."""
    if not isinstance(spec, dict):
        raise QueryError("The query must be an object.")
    select = spec.get("select") or []
    where = spec.get("where") or []
    group_by = spec.get("group_by") or []
    aggregate = spec.get("aggregate") or []
    order_by = spec.get("order_by")
    limit = spec.get("limit", DEFAULT_LIMIT)

    for name, value in (("select", select), ("where", where), ("group_by", group_by), ("aggregate", aggregate)):
        if not isinstance(value, list):
            raise QueryError(f"'{name}' must be a list.")
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        raise QueryError("'limit' must be a whole number.") from None
    limit = max(1, min(limit, MAX_LIMIT))

    exprs: list[str] = []
    out_cols: list[str] = []
    if group_by or aggregate:
        if select:
            raise QueryError("Use 'group_by' and 'aggregate' instead of 'select' when summarizing.")
        for g in group_by:
            c = _col(g, allowed)
            exprs.append(quote_ident(c))
            out_cols.append(c)
        for a in aggregate:
            if not isinstance(a, dict):
                raise QueryError("Each aggregate must be an object like {\"fn\": \"avg\", \"column\": \"ph\"}.")
            fn = str(a.get("fn", "")).lower()
            if fn not in FUNCS:
                raise QueryError(f"Unknown aggregate '{a.get('fn')}'. Use one of: {', '.join(FUNCS)}.")
            column = a.get("column")
            if fn == "count" and column in (None, "", "*"):
                exprs.append('COUNT(*) AS "count"')
                out_cols.append("count")
                continue
            c = _col(column, allowed)
            name = alias(fn, c)
            exprs.append(f"{fn.upper()}({quote_ident(c)}) AS {quote_ident(name)}")
            out_cols.append(name)
        if not exprs:
            raise QueryError("Nothing to return.")
    else:
        cols = [_col(c, allowed) for c in select] if select else list(allowed)
        exprs = [quote_ident(c) for c in cols]
        out_cols = cols

    clauses: list[str] = []
    params: list[Any] = []
    for f in where:
        if not isinstance(f, dict):
            raise QueryError("Each filter must be an object like {\"column\": \"pond_id\", \"op\": \"=\", \"value\": \"P1\"}.")
        c = _col(f.get("column"), allowed)
        op = f.get("op", "=")
        if op not in OPS:
            raise QueryError(f"Unknown operator '{op}'. Use one of: {', '.join(OPS)}.")
        clauses.append(f"{quote_ident(c)} {OPS[op]} ?")
        params.append(_value(f.get("value"), c, ds))

    sql = f"SELECT {', '.join(exprs)} FROM {quote_ident(ds.table)}"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    if group_by:
        sql += " GROUP BY " + ", ".join(quote_ident(g) for g in group_by)
    if order_by:
        if not isinstance(order_by, dict) or order_by.get("column") not in out_cols:
            raise QueryError(f"'order_by.column' must be one of the returned columns: {', '.join(out_cols)}.")
        direction = "DESC" if order_by.get("desc") else "ASC"
        sql += f" ORDER BY {quote_ident(order_by['column'])} {direction}"
    sql += f" LIMIT {limit + 1}"  # one extra row tells us whether the result was cut off
    return sql, params, limit, out_cols
