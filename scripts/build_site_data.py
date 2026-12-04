"""Regenerate docs/demo-data.json from the example catalog, so the web demo and the demo
agent worker use the same catalog, data and access rules as the real server.

    python examples/make_demo_data.py && python scripts/build_site_data.py
"""

from __future__ import annotations

import json
from pathlib import Path

from datagate.backends import open_backend
from datagate.catalog import load_catalog
from datagate.gate import Gate

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    catalog = load_catalog(ROOT / "examples/catalog.yaml")
    backend = open_backend(catalog.backend)
    datasets = {}
    for name, ds in catalog.datasets.items():
        owner = next(c for c in catalog.clients.values() if c.entitlements.get(name) == tuple(ds.columns))
        gate = Gate(catalog, owner, backend)
        full = gate.describe_dataset(name, 0)
        rows = backend.run(f'SELECT * FROM "{ds.table}"', [])
        datasets[name] = {
            "description": ds.description,
            "freshness": ds.freshness,
            "columns": {c["name"]: [c["type"], c["description"]] for c in full["columns"]},
            "rows": [{c: r[c] for c in ds.columns} for r in rows],
            "quality": gate.get_data_quality(name),
        }
    clients = {
        f"demo_{name}_key": {"name": name, "grants": {ds: list(cols) for ds, cols in c.entitlements.items()}}
        for name, c in catalog.clients.items()
    }
    backend.close()
    out = ROOT / "docs/demo-data.json"
    out.write_text(json.dumps({"datasets": datasets, "clients": clients}, separators=(",", ":")) + "\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
