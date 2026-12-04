"""Create small demo databases next to this file: demo.sqlite (and demo.duckdb if duckdb is installed).

Swap this for your real pipeline output later.
"""

from __future__ import annotations

import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).parent
REGIONS = ["Jiangsu", "Henan", "Heilongjiang", "Yunnan"]
CROPS = ["rice", "wheat", "corn"]


def build_rows(seed: int = 7):
    rng = random.Random(seed)
    yields = []
    for m in range(12):
        month = date(2026, m + 1, 1).isoformat()
        for region in REGIONS:
            for f in range(3):
                crop = rng.choice(CROPS)
                yields.append((month, region, f"{region[:2].upper()}-{f:03d}", crop, round(rng.uniform(4, 9), 2)))
    weather = []
    start = date(2026, 1, 1)
    for d in range(90):
        day = (start + timedelta(days=d)).isoformat()
        for region in REGIONS:
            weather.append((day, region, round(max(0.0, rng.gauss(3, 4)), 1), round(rng.uniform(-5, 30), 1)))
    return yields, weather


SCHEMA = [
    "CREATE TABLE crop_yields (month DATE, region TEXT, farm_id TEXT, crop TEXT, yield_t_ha DOUBLE)",
    "CREATE TABLE weather_daily (day DATE, region TEXT, rain_mm DOUBLE, temp_max_c DOUBLE)",
]


def write(conn, yields, weather):
    for stmt in SCHEMA:
        conn.execute(stmt)
    conn.executemany("INSERT INTO crop_yields VALUES (?, ?, ?, ?, ?)", yields)
    conn.executemany("INSERT INTO weather_daily VALUES (?, ?, ?, ?)", weather)
    conn.commit()


def main(out_dir: Path = HERE) -> None:
    yields, weather = build_rows()

    sqlite_path = out_dir / "demo.sqlite"
    sqlite_path.unlink(missing_ok=True)
    with sqlite3.connect(sqlite_path) as conn:
        write(conn, yields, weather)
    print(f"wrote {sqlite_path}")

    try:
        import duckdb
    except ImportError:
        print("duckdb not installed, skipped demo.duckdb")
        return
    duck_path = out_dir / "demo.duckdb"
    duck_path.unlink(missing_ok=True)
    conn = duckdb.connect(str(duck_path))
    write(conn, yields, weather)
    conn.close()
    print(f"wrote {duck_path}")


if __name__ == "__main__":
    main()
