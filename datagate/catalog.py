"""Load and validate the YAML catalog: backend, datasets, and clients."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


class CatalogError(ValueError):
    """The catalog file is missing something or is inconsistent."""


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


@dataclass(frozen=True)
class Client:
    name: str
    api_key_sha256: str
    # dataset name -> allowed column names
    entitlements: dict[str, tuple[str, ...]]


@dataclass(frozen=True)
class BackendConfig:
    type: str
    path: Path


@dataclass(frozen=True)
class Catalog:
    backend: BackendConfig
    datasets: dict[str, Dataset]
    clients: dict[str, Client] = field(default_factory=dict)

    def client_for_key(self, api_key: str) -> Client | None:
        digest = hash_key(api_key)
        for client in self.clients.values():
            if client.api_key_sha256 == digest:
                return client
        return None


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
        )

    clients: dict[str, Client] = {}
    seen_hashes: set[str] = set()
    for client_name, client_raw in (raw.get("clients") or {}).items():
        where = f"clients.{client_name}"
        key_hash = str(_require(client_raw, "api_key_sha256", where)).lower()
        if key_hash in seen_hashes:
            raise CatalogError(f"{where}: api_key_sha256 is already used by another client")
        seen_hashes.add(key_hash)

        entitlements: dict[str, tuple[str, ...]] = {}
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
        clients[client_name] = Client(client_name, key_hash, entitlements)

    return Catalog(backend=backend, datasets=datasets, clients=clients)


def load_catalog(path: str | Path) -> Catalog:
    path = Path(path)
    if not path.exists():
        raise CatalogError(f"catalog file not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return parse_catalog(raw, base_dir=path.parent)
