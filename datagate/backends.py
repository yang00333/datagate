"""Read-only data backends. Each backend only ever runs SQL that datagate builds itself."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any, Protocol

from .catalog import BackendConfig


def quote_ident(name: str) -> str:
    """Quote a SQL identifier (works for SQLite and DuckDB)."""
    return '"' + name.replace('"', '""') + '"'


class Backend(Protocol):
    def sample(self, table: str, columns: tuple[str, ...], limit: int) -> list[dict[str, Any]]: ...
    def row_count(self, table: str) -> int: ...
    def run(self, sql: str, params: list[Any]) -> list[dict[str, Any]]: ...
    def close(self) -> None: ...


class SQLiteBackend:
    def __init__(self, path: Path):
        # mode=ro opens the file read-only; it fails if the file does not exist
        self._conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
        self._lock = threading.Lock()

    def _fetch(self, sql: str, params: list[Any] | None = None) -> tuple[list[str], list[tuple]]:
        # one connection is shared by all clients of an HTTP server; queries take turns
        with self._lock:
            cur = self._conn.execute(sql, params or [])
            names = [d[0] for d in cur.description]
            return names, cur.fetchall()

    def sample(self, table, columns, limit):
        cols = ", ".join(quote_ident(c) for c in columns)
        names, rows = self._fetch(f"SELECT {cols} FROM {quote_ident(table)} LIMIT {int(limit)}")
        return [dict(zip(names, r)) for r in rows]

    def row_count(self, table):
        _, rows = self._fetch(f"SELECT COUNT(*) FROM {quote_ident(table)}")
        return int(rows[0][0])

    def run(self, sql, params):
        names, rows = self._fetch(sql, params)
        return [dict(zip(names, r)) for r in rows]

    def close(self):
        self._conn.close()


class DuckDBBackend:
    def __init__(self, path: Path):
        try:
            import duckdb
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise RuntimeError("DuckDB backend needs: pip install 'datagate[duckdb]'") from exc
        self._conn = duckdb.connect(str(path), read_only=True)
        self._lock = threading.Lock()

    def _fetch(self, sql: str, params: list[Any] | None = None) -> tuple[list[str], list[tuple]]:
        # one connection is shared by all clients of an HTTP server; queries take turns
        with self._lock:
            cur = self._conn.execute(sql, params or [])
            names = [d[0] for d in cur.description]
            return names, cur.fetchall()

    def sample(self, table, columns, limit):
        cols = ", ".join(quote_ident(c) for c in columns)
        names, rows = self._fetch(f"SELECT {cols} FROM {quote_ident(table)} LIMIT {int(limit)}")
        return [dict(zip(names, r)) for r in rows]

    def row_count(self, table):
        _, rows = self._fetch(f"SELECT COUNT(*) FROM {quote_ident(table)}")
        return int(rows[0][0])

    def run(self, sql, params):
        names, rows = self._fetch(sql, params)
        return [dict(zip(names, r)) for r in rows]

    def close(self):
        self._conn.close()


def open_backend(config: BackendConfig) -> Backend:
    if config.type == "sqlite":
        return SQLiteBackend(config.path)
    if config.type == "duckdb":
        return DuckDBBackend(config.path)
    raise ValueError(f"unknown backend type: {config.type}")
