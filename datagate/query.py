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

It also groups by time ({"column": "ts", "bucket": "day"}), filters with in / not_in / between /
contains / is_null, and filters on totals with `having`.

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
MAX_LIST = 100
NUMERIC_TYPES = {"float", "int", "integer", "double", "number", "decimal"}
TIME_TYPES = {"timestamp", "datetime", "date"}
TEXT_TYPES = {"text", "string", "varchar"}
BUCKETS = ("hour", "day", "week", "month", "year")
LIST_OPS = ("in", "not_in", "between")
FILTER_OPS = tuple(OPS) + LIST_OPS + ("contains", "is_null")
HAVING_OPS = tuple(OPS) + ("between",)


class QueryError(ValueError):
    """The query spec is invalid. The message is safe to show to the agent."""


@dataclass(frozen=True)
class Context:
    """Who is asking. Without it, queries see plain columns only (no links, metrics or row rules)."""

    catalog: Catalog
    client: Client

    @property
    def dialect(self) -> str:
        return self.catalog.backend.type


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


def bucket_sql(expr: str, bucket: str, dialect: str) -> str:
    """Time bucket from an ISO timestamp or date, as text: '2026-06-01 13:00', '2026-06-01', week start (Monday), '2026-06', '2026'."""
    text = f"CAST({expr} AS TEXT)"
    if bucket == "hour":
        return f"(REPLACE(SUBSTR({text}, 1, 13), 'T', ' ') || ':00')"
    if bucket == "day":
        return f"SUBSTR({text}, 1, 10)"
    if bucket == "month":
        return f"SUBSTR({text}, 1, 7)"
    if bucket == "year":
        return f"SUBSTR({text}, 1, 4)"
    if dialect == "duckdb":
        return f"STRFTIME(DATE_TRUNC('week', CAST(SUBSTR({text}, 1, 10) AS DATE)), '%Y-%m-%d')"
    return f"DATE(SUBSTR({text}, 1, 10), 'weekday 0', '-6 days')"


def _filter_sql(expr: str, col: str, ds: Dataset, op: Any, value: Any, ops: tuple[str, ...]) -> tuple[str, list[Any]]:
    """One condition. `col`/`ds` give the column's type for casting values."""
    if op not in ops:
        raise QueryError(f"Unknown operator '{op}'. Use one of: {', '.join(ops)}.")
    if op in OPS:
        return f"{expr} {OPS[op]} ?", [_value(value, col, ds)]
    if op == "is_null":
        value = {"true": True, "false": False}.get(value, value) if isinstance(value, str) else value
        if not isinstance(value, bool):
            raise QueryError("'is_null' needs value true or false.")
        return f"{expr} IS {'' if value else 'NOT '}NULL", []
    if op == "contains":
        if ds.columns[col].type.lower() not in TEXT_TYPES:
            raise QueryError(f"'contains' works on text columns; '{col}' is {ds.columns[col].type}.")
        if not isinstance(value, str) or not value:
            raise QueryError("'contains' needs a non-empty text value.")
        return f"INSTR(LOWER({expr}), LOWER(?)) > 0", [value]
    # in / not_in / between take a list
    if not isinstance(value, list) or not value or len(value) > MAX_LIST or any(v is None for v in value):
        raise QueryError(f"'{op}' needs a list of 1 to {MAX_LIST} values, without nulls.")
    if op == "between":
        if len(value) != 2:
            raise QueryError("'between' needs a list of two values: [low, high].")
        return f"{expr} BETWEEN ? AND ?", [_value(v, col, ds) for v in value]
    marks = ", ".join("?" for _ in value)
    return f"{expr} {'NOT IN' if op == 'not_in' else 'IN'} ({marks})", [_value(v, col, ds) for v in value]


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
    """Return (aggregate expression without alias, its params, output name)."""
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
    return expr, params, metric.name


def build_sql(spec: dict[str, Any], ds: Dataset, allowed: tuple[str, ...],
              ctx: Context | None = None) -> tuple[str, list[Any], int, list[str]]:
    """Return (sql, params, limit, output_columns). Raises QueryError on a bad spec."""
    if not isinstance(spec, dict):
        raise QueryError("The query must be an object.")
    select = spec.get("select") or []
    where = spec.get("where") or []
    group_by = spec.get("group_by") or []
    aggregate = spec.get("aggregate") or []
    having = spec.get("having") or []
    order_by = spec.get("order_by")
    limit = spec.get("limit", DEFAULT_LIMIT)
    dialect = ctx.dialect if ctx is not None else "sqlite"

    for name, value in (("select", select), ("where", where), ("group_by", group_by), ("aggregate", aggregate), ("having", having)):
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
    aggs: dict[str, tuple[str, list[Any]]] = {}     # output name -> (expression, params), for `having`
    if having and not aggregate:
        raise QueryError("'having' filters on aggregate results; add 'aggregate' too.")
    if group_by or aggregate:
        if select:
            raise QueryError("Use 'group_by' and 'aggregate' instead of 'select' when summarizing.")
        for g in group_by:
            if isinstance(g, str) and ":" in g:          # short form "ts:day"
                column, _, bucket = g.rpartition(":")
                g = {"column": column, "bucket": bucket}
            if isinstance(g, dict):
                expr, g_ds, g_col = scope.column(g.get("column"))
                bucket = g.get("bucket")
                if bucket not in BUCKETS:
                    raise QueryError(f"Unknown bucket '{bucket}'. Use one of: {', '.join(BUCKETS)}.")
                if g_ds.columns[g_col].type.lower() not in TIME_TYPES:
                    raise QueryError(f"Time buckets work on date or timestamp columns; '{g['column']}' is {g_ds.columns[g_col].type}.")
                expr = bucket_sql(expr, bucket, dialect)
                name = f"{g['column']}_{bucket}"
            else:
                expr, _, _ = scope.column(g)
                name = g
            exprs.append(f"{expr} AS {quote_ident(name)}")
            group_exprs.append(expr)
            out_cols.append(name)
        for a in aggregate:
            if not isinstance(a, dict):
                raise QueryError("Each aggregate must be an object like {\"fn\": \"avg\", \"column\": \"ph\"} "
                                 "or {\"metric\": \"total_feed_kg\"}.")
            if "metric" in a:
                expr, params, name = _metric(a["metric"], scope)
                exprs.append(f"{expr} AS {quote_ident(name)}")
                select_params += params
                out_cols.append(name)
                aggs[name] = (expr, params)
                continue
            fn = str(a.get("fn", "")).lower()
            if fn not in FUNCS:
                raise QueryError(f"Unknown aggregate '{a.get('fn')}'. Use one of: {', '.join(FUNCS)}.")
            column = a.get("column")
            if fn == "count" and column in (None, "", "*"):
                exprs.append('COUNT(*) AS "count"')
                out_cols.append("count")
                aggs["count"] = ("COUNT(*)", [])
                continue
            expr, _, _ = scope.column(column)
            name = alias(fn, column)
            exprs.append(f"{fn.upper()}({expr}) AS {quote_ident(name)}")
            out_cols.append(name)
            aggs[name] = (f"{fn.upper()}({expr})", [])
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
        value = f["values"] if "values" in f else f.get("value")
        cond, params = _filter_sql(expr, col, col_ds, f.get("op", "="), value, FILTER_OPS)
        clauses.append(cond)
        where_params += params

    having_sql: list[str] = []
    having_params: list[Any] = []
    for h in having:
        if not isinstance(h, dict) or h.get("column") not in aggs:
            raise QueryError(f"Each 'having' filter needs a column that is an aggregate result: {', '.join(aggs) or 'none'}.")
        expr, params = aggs[h["column"]]
        op, value = h.get("op", "="), (h["values"] if "values" in h else h.get("value"))
        if op not in HAVING_OPS:
            raise QueryError(f"Unknown operator '{op}'. Use one of: {', '.join(HAVING_OPS)}.")
        values = value if op == "between" else [value]
        if (op == "between" and (not isinstance(value, list) or len(value) != 2)) or \
                any(isinstance(v, bool) or not isinstance(v, (int, float, str)) for v in values):
            raise QueryError("'having' values must be numbers ('between' takes [low, high]).")
        try:
            values = [float(v) for v in values]
        except ValueError:
            raise QueryError("'having' values must be numbers.") from None
        cmp = "BETWEEN ? AND ?" if op == "between" else f"{OPS[op]} ?"
        having_sql.append(f"{expr} {cmp}")
        having_params += params + values

    sql = f"SELECT {', '.join(exprs)} FROM {quote_ident(ds.table)} AS t0"
    if scope.join_sql:
        sql += " " + " ".join(scope.join_sql)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    if group_exprs:
        sql += " GROUP BY " + ", ".join(group_exprs)
    if having_sql:
        sql += " HAVING " + " AND ".join(having_sql)
    if order_by:
        if not isinstance(order_by, dict) or order_by.get("column") not in out_cols:
            raise QueryError(f"'order_by.column' must be one of the returned columns: {', '.join(out_cols)}.")
        direction = "DESC" if order_by.get("desc") else "ASC"
        sql += f" ORDER BY {quote_ident(order_by['column'])} {direction}"
    sql += f" LIMIT {limit + 1}"  # one extra row tells us whether the result was cut off
    return sql, select_params + scope.join_params + where_params + having_params, limit, out_cols
