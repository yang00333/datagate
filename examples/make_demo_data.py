"""Load the Data-to-AI Foundations outputs in examples/foundations/ into demo databases.

Writes demo.sqlite (and demo.duckdb if duckdb is installed) next to this file.
To use your own pipeline run, point TABLES at its output CSVs.
"""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

HERE = Path(__file__).parent
TABLES = {
    "pond_conditions": HERE / "foundations/aquaculture/analytics_dashboard.csv",
    "test_capacity_plan": HERE / "foundations/semiconductor_test/planning_dashboard.csv",
    # small reference tables the ontology links to (demo data)
    "farms": HERE / "reference/farms.csv",
    "ponds": HERE / "reference/ponds.csv",
    "products": HERE / "reference/products.csv",
}


def _cast(value: str):
    if value == "":
        return None
    if value in ("True", "False"):
        return value.lower()
    try:
        return float(value)
    except ValueError:
        return value


def read_csv(path: Path) -> tuple[list[str], list[tuple]]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        rows = [tuple(_cast(v) for v in row) for row in reader]
    return header, rows


def _sql_type(values) -> str:
    present = [v for v in values if v is not None]
    return "DOUBLE" if present and all(isinstance(v, float) for v in present) else "TEXT"


def write(conn, tables: dict[str, tuple[list[str], list[tuple]]]) -> None:
    for name, (header, rows) in tables.items():
        cols = ", ".join(f'"{c}" {_sql_type([r[i] for r in rows])}' for i, c in enumerate(header))
        conn.execute(f'CREATE TABLE "{name}" ({cols})')
        marks = ", ".join("?" for _ in header)
        conn.executemany(f'INSERT INTO "{name}" VALUES ({marks})', rows)
    conn.commit()


def main(out_dir: Path = HERE) -> None:
    tables = {name: read_csv(path) for name, path in TABLES.items()}

    sqlite_path = out_dir / "demo.sqlite"
    sqlite_path.unlink(missing_ok=True)
    with sqlite3.connect(sqlite_path) as conn:
        write(conn, tables)
    print(f"wrote {sqlite_path}")

    try:
        import duckdb
    except ImportError:
        print("duckdb not installed, skipped demo.duckdb")
        return
    duck_path = out_dir / "demo.duckdb"
    duck_path.unlink(missing_ok=True)
    conn = duckdb.connect(str(duck_path))
    write(conn, tables)
    conn.close()
    print(f"wrote {duck_path}")


if __name__ == "__main__":
    main()
