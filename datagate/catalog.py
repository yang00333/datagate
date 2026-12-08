"""Load and validate the YAML catalog: backend, datasets, links, metrics, and clients.

Besides datasets and grants, the catalog is a light ontology: each dataset names the business
object it describes, links say how objects connect, metrics define business numbers once, and
row rules give row-level access that can follow links. Everything is checked at load time, so a
typo stops the server from starting instead of leaking or breaking at query time.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


class CatalogError(ValueError):
    """The catalog file is missing something or is inconsistent."""


OPS = {"=": "=", "!=": "<>", ">": ">", ">=": ">=", "<": "<", "<=": "<="}
FUNCS = ("count", "sum", "avg", "min", "max")


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    description: str = ""


@dataclass(frozen=True)
class QualitySource:
    """Where to read a dataset's quality evidence: a pipeline run report and the profile in it."""

    report: Path
    profile: str


@dataclass(frozen=True)
class Dataset:
    name: str
    table: str
    description: str
    columns: dict[str, Column]
    freshness: str = ""
    quality: QualitySource | None = None
    object: str = ""          # the business object one row describes, e.g. "Pond"


@dataclass(frozen=True)
class Filter:
    column: str
    op: str
    value: Any


@dataclass(frozen=True)
class Link:
    """source.source_column points at target.target_column (many-to-one)."""

    name: str
    source: str
    source_column: str
    target: str
    target_column: str
    description: str = ""


@dataclass(frozen=True)
class Metric:
    name: str
    dataset: str
    fn: str
    column: str | None
    where: tuple[Filter, ...] = ()
    description: str = ""

    def definition(self) -> str:
        text = f"{self.fn}({self.column or '*'})"
        if self.where:
            text += " where " + " and ".join(f"{f.column} {f.op} {_show(f.value)}" for f in self.where)
        return text


@dataclass(frozen=True)
class RowRule:
    """Only rows where `column op value` holds, on this dataset or on the object reached via links."""

    via: tuple[str, ...]
    column: str
    op: str
    value: Any


@dataclass(frozen=True)
class Client:
    name: str
    api_key_sha256: str
    # dataset name -> allowed column names
    entitlements: dict[str, tuple[str, ...]]
    # dataset name -> row rules that all must hold (no entry = all rows)
    row_rules: dict[str, tuple[RowRule, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class BackendConfig:
    type: str
    path: Path


@dataclass(frozen=True)
class Catalog:
    backend: BackendConfig
    datasets: dict[str, Dataset]
    clients: dict[str, Client] = field(default_factory=dict)
    links: dict[str, dict[str, Link]] = field(default_factory=dict)   # source dataset -> name -> link
    metrics: dict[str, Metric] = field(default_factory=dict)

    def visible_links(self, client: Client, dataset: str) -> list[Link]:
        """Links a client may follow from a dataset: both ends granted, and the join columns too."""
        out = []
        for link in self.links.get(dataset, {}).values():
            src = client.entitlements.get(link.source)
            dst = client.entitlements.get(link.target)
            if src and dst and link.source_column in src and link.target_column in dst:
                out.append(link)
        return out

    def visible_metrics(self, client: Client, dataset: str) -> list[Metric]:
        """Metrics on a dataset whose every column the client may see."""
        allowed = client.entitlements.get(dataset)
        if not allowed:
            return []
        return [m for m in self.metrics.values() if m.dataset == dataset
                and (m.column is None or m.column in allowed) and all(f.column in allowed for f in m.where)]

    def client_for_key(self, api_key: str) -> Client | None:
        digest = hash_key(api_key)
        for client in self.clients.values():
            if client.api_key_sha256 == digest:
                return client
        return None


def _show(value: Any) -> str:
    return ("true" if value else "false") if isinstance(value, bool) else str(value)


def hash_key(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def _require(mapping: dict[str, Any], key: str, where: str) -> Any:
    if not isinstance(mapping, dict) or key not in mapping:
        raise CatalogError(f"{where}: missing required field '{key}'")
    return mapping[key]


def parse_catalog(raw: dict[str, Any], base_dir: Path) -> Catalog:
    backend_raw = _require(raw, "backend", "catalog")
    backend_type = _require(backend_raw, "type", "backend")
    if backend_type not in ("duckdb", "sqlite"):
        raise CatalogError(f"backend: type must be 'duckdb' or 'sqlite', got '{backend_type}'")
    backend_path = Path(_require(backend_raw, "path", "backend"))
    if not backend_path.is_absolute():
        backend_path = base_dir / backend_path
    backend = BackendConfig(type=backend_type, path=backend_path)

    datasets: dict[str, Dataset] = {}
    for ds_name, ds_raw in (_require(raw, "datasets", "catalog") or {}).items():
        where = f"datasets.{ds_name}"
        cols_raw = _require(ds_raw, "columns", where) or {}
        if not cols_raw:
            raise CatalogError(f"{where}: needs at least one column")
        columns = {
            col_name: Column(
                name=col_name,
                type=str(_require(col_raw, "type", f"{where}.columns.{col_name}")),
                description=str(col_raw.get("description", "")),
            )
            for col_name, col_raw in cols_raw.items()
        }
        quality = None
        if ds_raw.get("quality"):
            q_raw = ds_raw["quality"]
            report = Path(_require(q_raw, "report", f"{where}.quality"))
            if not report.is_absolute():
                report = base_dir / report
            quality = QualitySource(report=report, profile=str(_require(q_raw, "profile", f"{where}.quality")))
        datasets[ds_name] = Dataset(
            name=ds_name,
            table=str(ds_raw.get("table", ds_name)),
            description=str(ds_raw.get("description", "")),
            columns=columns,
            freshness=str(ds_raw.get("freshness", "")),
            quality=quality,
            object=str(ds_raw.get("object", "")),
        )

    links = _parse_links(raw.get("links") or [], datasets)
    metrics = _parse_metrics(raw.get("metrics") or {}, datasets)

    clients: dict[str, Client] = {}
    seen_hashes: set[str] = set()
    for client_name, client_raw in (raw.get("clients") or {}).items():
        where = f"clients.{client_name}"
        key_hash = str(_require(client_raw, "api_key_sha256", where)).lower()
        if key_hash in seen_hashes:
            raise CatalogError(f"{where}: api_key_sha256 is already used by another client")
        seen_hashes.add(key_hash)

        entitlements: dict[str, tuple[str, ...]] = {}
        row_rules: dict[str, tuple[RowRule, ...]] = {}
        for ds_name, grant in (client_raw.get("datasets") or {}).items():
            if ds_name not in datasets:
                raise CatalogError(f"{where}: grants unknown dataset '{ds_name}'")
            ds = datasets[ds_name]
            cols = (grant or {}).get("columns", "all")
            if cols == "all":
                allowed = tuple(ds.columns)
            else:
                unknown = [c for c in cols if c not in ds.columns]
                if unknown:
                    raise CatalogError(f"{where}.{ds_name}: unknown columns {unknown}")
                allowed = tuple(c for c in ds.columns if c in cols)  # keep catalog order
            entitlements[ds_name] = allowed
            rules = (grant or {}).get("rows")
            if rules:
                row_rules[ds_name] = tuple(
                    _parse_row_rule(r, ds_name, datasets, links, f"{where}.{ds_name}.rows")
                    for r in (rules if isinstance(rules, list) else [rules])
                )
        clients[client_name] = Client(client_name, key_hash, entitlements, row_rules)

    return Catalog(backend=backend, datasets=datasets, clients=clients, links=links, metrics=metrics)


def _dotted(value: Any, where: str, datasets: dict[str, Dataset]) -> tuple[str, str]:
    if not isinstance(value, str) or value.count(".") != 1:
        raise CatalogError(f"{where}: write it as dataset.column, got '{value}'")
    ds, col = value.split(".")
    if ds not in datasets:
        raise CatalogError(f"{where}: unknown dataset '{ds}'")
    if col not in datasets[ds].columns:
        raise CatalogError(f"{where}: dataset '{ds}' has no column '{col}'")
    return ds, col


def _parse_links(raw: Any, datasets: dict[str, Dataset]) -> dict[str, dict[str, Link]]:
    if not isinstance(raw, list):
        raise CatalogError("links: must be a list")
    links: dict[str, dict[str, Link]] = {}
    for i, item in enumerate(raw):
        where = f"links[{i}]"
        name = str(_require(item, "name", where))
        if not name.isidentifier():
            raise CatalogError(f"{where}: name '{name}' must be a single word (letters, digits, _)")
        source, source_col = _dotted(_require(item, "from", where), f"{where}.from", datasets)
        target, target_col = _dotted(_require(item, "to", where), f"{where}.to", datasets)
        if name in datasets[source].columns:
            raise CatalogError(f"{where}: name '{name}' clashes with a column of '{source}'")
        if name in links.get(source, {}):
            raise CatalogError(f"{where}: '{source}' already has a link named '{name}'")
        links.setdefault(source, {})[name] = Link(name, source, source_col, target, target_col,
                                                  str(item.get("description", "")))
    return links


def _parse_filter(raw: Any, ds: Dataset, where: str) -> Filter:
    column = _require(raw, "column", where)
    if column not in ds.columns:
        raise CatalogError(f"{where}: dataset '{ds.name}' has no column '{column}'")
    op = raw.get("op", "=")
    if op not in OPS:
        raise CatalogError(f"{where}: unknown operator '{op}'")
    return Filter(column, op, _require(raw, "value", where))


def _parse_metrics(raw: Any, datasets: dict[str, Dataset]) -> dict[str, Metric]:
    if not isinstance(raw, dict):
        raise CatalogError("metrics: must be a mapping of name -> definition")
    metrics: dict[str, Metric] = {}
    for name, item in raw.items():
        where = f"metrics.{name}"
        if not str(name).isidentifier():
            raise CatalogError(f"{where}: name must be a single word (letters, digits, _)")
        ds_name = _require(item, "dataset", where)
        if ds_name not in datasets:
            raise CatalogError(f"{where}: unknown dataset '{ds_name}'")
        ds = datasets[ds_name]
        fn = str(_require(item, "fn", where)).lower()
        if fn not in FUNCS:
            raise CatalogError(f"{where}: fn must be one of {', '.join(FUNCS)}")
        column = item.get("column")
        if column is None and fn != "count":
            raise CatalogError(f"{where}: '{fn}' needs a column")
        if column is not None and column not in ds.columns:
            raise CatalogError(f"{where}: dataset '{ds_name}' has no column '{column}'")
        filters = item.get("where") or []
        if not isinstance(filters, list):
            raise CatalogError(f"{where}.where: must be a list")
        metrics[str(name)] = Metric(
            name=str(name), dataset=ds_name, fn=fn, column=column,
            where=tuple(_parse_filter(f, ds, f"{where}.where[{i}]") for i, f in enumerate(filters)),
            description=str(item.get("description", "")),
        )
    return metrics


def _parse_row_rule(raw: Any, ds_name: str, datasets: dict[str, Dataset],
                    links: dict[str, dict[str, Link]], where: str) -> RowRule:
    via_raw = raw.get("via") if isinstance(raw, dict) else None
    via = tuple(via_raw.split(".")) if isinstance(via_raw, str) else tuple(via_raw or ())
    current = ds_name
    for step in via:
        link = links.get(current, {}).get(step)
        if link is None:
            raise CatalogError(f"{where}: '{current}' has no link named '{step}'")
        current = link.target
    f = _parse_filter(raw, datasets[current], where)
    return RowRule(via, f.column, f.op, f.value)


def load_catalog(path: str | Path) -> Catalog:
    path = Path(path)
    if not path.exists():
        raise CatalogError(f"catalog file not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return parse_catalog(raw, base_dir=path.parent)
