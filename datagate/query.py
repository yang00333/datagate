"""The `query` tool: structured, read-only questions an agent can ask without writing SQL.

Agents send a small JSON spec (filters, group-by, aggregates, order, limit). datagate checks
every column against the client's grants and builds the SQL itself, with values bound as
parameters, so a client can never reach a column, row or table it isn't entitled to.

On top of plain columns the spec understands the catalog's ontology:
  - linked columns, written <link>.<column> (e.g. "pond.species", "pond.farm.region"). datagate
    joins along declared links only, and only when the client is granted both ends.
  - metrics, written {"metric": "total_feed_kg"} in `aggregate`, computed from the catalog's
    single definition.
  - row rules from the client's grants, added to every query (including joined objects).

The same spec is implemented in JavaScript in docs/gate.js for the web demo; tests keep the two
in step.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .backends import quote_ident
from .catalog import FUNCS, OPS, Catalog, Client, Dataset, RowRule

DEFAULT_LIMIT = 50
MAX_LIMIT = 100
NUMERIC_TYPES = {"float", "int", "integer", "double", "number", "decimal"}


class QueryError(ValueError):
    """The query spec is invalid. The message is safe to show to the agent."""


@dataclass(frozen=True)
class Context:
    """Who is asking. Without it, queries see plain columns only (no links, metrics or row rules)."""

    catalog: Catalog
    client: Client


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


def row_rule_sql(catalog: Catalog, dataset: str, table_alias: str, rule: RowRule, counter: list[int]) -> tuple[str, list[Any]]:
    """SQL for one row rule. A rule that goes `via` links becomes a nested IN (subquery)."""
    ds = catalog.datasets[dataset]
    if not rule.via:
        return f"{table_alias}.{quote_ident(rule.column)} {OPS[rule.op]} ?", [_value(rule.value, rule.column, ds)]
    link = catalog.links[dataset][rule.via[0]]
    counter[0] += 1
    sub = f"r{counter[0]}"
    inner, params = row_rule_sql(catalog, link.target, sub,
                                 RowRule(rule.via[1:], rule.column, rule.op, rule.value), counter)
    target = catalog.datasets[link.target]
    return (f"{table_alias}.{quote_ident(link.source_column)} IN (SELECT {sub}.{quote_ident(link.target_column)} "
            f"FROM {quote_ident(target.table)} AS {sub} WHERE {inner})"), params


class _Scope:
    """Resolves column references (plain or linked) and collects the joins they need."""

    def __init__(self, ds: Dataset, allowed: tuple[str, ...], ctx: Context | None):
        self.ds, self.allowed, self.ctx = ds, allowed, ctx
        self.joins: dict[tuple[str, ...], tuple[str, Dataset, tuple[str, ...]]] = {}
        self.join_sql: list[str] = []
        self.join_params: list[Any] = []
        self.counter = [0]

    def _unknown(self, ref: Any) -> QueryError:
        hint = "describe_dataset" if self.ctx is None else "describe_dataset or describe_ontology"
        return QueryError(f"Unknown column '{ref}'. Call {hint} to see the columns you can use.")

    def _path(self, path: tuple[str, ...], ref: str) -> tuple[str, Dataset, tuple[str, ...]]:
        if not path:
            return "t0", self.ds, self.allowed
        if path in self.joins:
            return self.joins[path]
        parent_alias, parent, _ = self._path(path[:-1], ref)
        if self.ctx is None:
            raise self._unknown(ref)
        link = next((l for l in self.ctx.catalog.visible_links(self.ctx.client, parent.name) if l.name == path[-1]), None)
        if link is None:
            raise self._unknown(ref)
        target = self.ctx.catalog.datasets[link.target]
        table_alias = f"t{len(self.joins) + 1}"
        on = f"{parent_alias}.{quote_ident(link.source_column)} = {table_alias}.{quote_ident(link.target_column)}"
        # the linked object's own row rules: rows the client can't see join as empty (NULL) values
        for rule in self.ctx.client.row_rules.get(link.target, ()):
            cond, params = row_rule_sql(self.ctx.catalog, link.target, table_alias, rule, self.counter)
            on += f" AND {cond}"
            self.join_params += params
        self.join_sql.append(f"LEFT JOIN {quote_ident(target.table)} AS {table_alias} ON {on}")
        self.joins[path] = (table_alias, target, self.ctx.client.entitlements[link.target])
        return self.joins[path]

    def column(self, ref: Any) -> tuple[str, Dataset, str]:
        """Return (sql expression, dataset the column lives in, column name)."""
        if not isinstance(ref, str) or not ref:
            raise self._unknown(ref)
        *path, col = ref.split(".")
        table_alias, ds, allowed = self._path(tuple(path), ref)
        if col not in allowed:
            raise self._unknown(ref)
        return f"{table_alias}.{quote_ident(col)}", ds, col


def _metric(name: Any, scope: _Scope) -> tuple[str, list[Any], str]:
    ctx = scope.ctx
    metric = ctx.catalog.metrics.get(name) if ctx and isinstance(name, str) else None
    if metric is None or metric not in ctx.catalog.visible_metrics(ctx.client, scope.ds.name):
        raise QueryError(f"Unknown metric '{name}'. Call describe_ontology to see the metrics you can use.")
    conds, params = [], []
    for f in metric.where:
        conds.append(f"t0.{quote_ident(f.column)} {OPS[f.op]} ?")
        params.append(_value(f.value, f.column, scope.ds))
    cond = " AND ".join(conds)
    col = f"t0.{quote_ident(metric.column)}" if metric.column else None
    if metric.fn == "count" and not col:
        expr = f"COUNT(CASE WHEN {cond} THEN 1 END)" if cond else "COUNT(*)"
    else:
        inner = f"CASE WHEN {cond} THEN {col} END" if cond else col
        expr = f"{metric.fn.upper()}({inner})"
    return f"{expr} AS {quote_ident(metric.name)}", params, metric.name


def build_sql(spec: dict[str, Any], ds: Dataset, allowed: tuple[str, ...],
              ctx: Context | None = None) -> tuple[str, list[Any], int, list[str]]:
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

    scope = _Scope(ds, allowed, ctx)
    exprs: list[str] = []
    select_params: list[Any] = []
    out_cols: list[str] = []
    group_exprs: list[str] = []
    if group_by or aggregate:
        if select:
            raise QueryError("Use 'group_by' and 'aggregate' instead of 'select' when summarizing.")
        for g in group_by:
            expr, _, _ = scope.column(g)
            exprs.append(f"{expr} AS {quote_ident(g)}")
            group_exprs.append(expr)
            out_cols.append(g)
        for a in aggregate:
            if not isinstance(a, dict):
                raise QueryError("Each aggregate must be an object like {\"fn\": \"avg\", \"column\": \"ph\"} "
                                 "or {\"metric\": \"total_feed_kg\"}.")
            if "metric" in a:
                expr, params, name = _metric(a["metric"], scope)
                exprs.append(expr)
                select_params += params
                out_cols.append(name)
                continue
            fn = str(a.get("fn", "")).lower()
            if fn not in FUNCS:
                raise QueryError(f"Unknown aggregate '{a.get('fn')}'. Use one of: {', '.join(FUNCS)}.")
            column = a.get("column")
            if fn == "count" and column in (None, "", "*"):
                exprs.append('COUNT(*) AS "count"')
                out_cols.append("count")
                continue
            expr, _, _ = scope.column(column)
            name = alias(fn, column)
            exprs.append(f"{fn.upper()}({expr}) AS {quote_ident(name)}")
            out_cols.append(name)
        if not exprs:
            raise QueryError("Nothing to return.")
    else:
        cols = select if select else list(allowed)
        for c in cols:
            expr, _, _ = scope.column(c)
            exprs.append(f"{expr} AS {quote_ident(c)}")
            out_cols.append(c)

    clauses: list[str] = []
    where_params: list[Any] = []
    if ctx is not None:
        for rule in ctx.client.row_rules.get(ds.name, ()):
            cond, params = row_rule_sql(ctx.catalog, ds.name, "t0", rule, scope.counter)
            clauses.append(cond)
            where_params += params
    for f in where:
        if not isinstance(f, dict):
            raise QueryError("Each filter must be an object like {\"column\": \"pond_id\", \"op\": \"=\", \"value\": \"P1\"}.")
        expr, col_ds, col = scope.column(f.get("column"))
        op = f.get("op", "=")
        if op not in OPS:
            raise QueryError(f"Unknown operator '{op}'. Use one of: {', '.join(OPS)}.")
        clauses.append(f"{expr} {OPS[op]} ?")
        where_params.append(_value(f.get("value"), col, col_ds))

    sql = f"SELECT {', '.join(exprs)} FROM {quote_ident(ds.table)} AS t0"
    if scope.join_sql:
        sql += " " + " ".join(scope.join_sql)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    if group_exprs:
        sql += " GROUP BY " + ", ".join(group_exprs)
    if order_by:
        if not isinstance(order_by, dict) or order_by.get("column") not in out_cols:
            raise QueryError(f"'order_by.column' must be one of the returned columns: {', '.join(out_cols)}.")
        direction = "DESC" if order_by.get("desc") else "ASC"
        sql += f" ORDER BY {quote_ident(order_by['column'])} {direction}"
    sql += f" LIMIT {limit + 1}"  # one extra row tells us whether the result was cut off
    return sql, select_params + scope.join_params + where_params, limit, out_cols
