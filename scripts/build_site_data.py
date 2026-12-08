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
            "object": ds.object,
            "columns": {c["name"]: [c["type"], c["description"]] for c in full["columns"]},
            "rows": [{c: r[c] for c in ds.columns} for r in rows],
            "quality": gate.get_data_quality(name) if ds.quality else None,
        }
    clients = {
        f"demo_{name}_key": {
            "name": name,
            "grants": {ds: list(cols) for ds, cols in c.entitlements.items()},
            "rows": {ds: [{"via": list(r.via), "column": r.column, "op": r.op, "value": r.value} for r in rules]
                     for ds, rules in c.row_rules.items()},
        }
        for name, c in catalog.clients.items()
    }
    links = [{"name": l.name, "source": l.source, "source_column": l.source_column, "target": l.target,
              "target_column": l.target_column, "description": l.description}
             for by_name in catalog.links.values() for l in by_name.values()]
    metrics = {m.name: {"dataset": m.dataset, "fn": m.fn, "column": m.column, "description": m.description,
                        "where": [{"column": f.column, "op": f.op, "value": f.value} for f in m.where],
                        "definition": m.definition()}
               for m in catalog.metrics.values()}
    backend.close()
    out = ROOT / "docs/demo-data.json"
    out.write_text(json.dumps({"datasets": datasets, "clients": clients, "links": links, "metrics": metrics}, separators=(",", ":")) + "\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
