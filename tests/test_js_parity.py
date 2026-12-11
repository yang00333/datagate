"""The web demo (docs/gate.js) must give the same answers as the real server."""

import json
import math
import shutil
import os
import subprocess
import sys
from pathlib import Path

import pytest

from datagate.gate import NotFound, QueryError

ROOT = Path(__file__).parent.parent
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

CALLS = [
    ("pond_ops", "list_datasets", {}),
    ("feed_partner", "describe_dataset", {"dataset": "pond_conditions", "sample_rows": 3}),
    ("materials_supplier", "describe_dataset", {"dataset": "test_capacity_plan", "sample_rows": 2}),
    ("test_ops", "get_data_quality", {"dataset": "test_capacity_plan"}),
    ("feed_partner", "get_data_quality", {"dataset": "test_capacity_plan"}),
    ("pond_ops", "query", {"dataset": "pond_conditions", "select": ["ts", "do_min_mg_l"],
                           "where": [{"column": "do_min_mg_l", "op": "<", "value": "4.8"}],
                           "order_by": {"column": "do_min_mg_l"}, "limit": 5}),
    ("pond_ops", "query", {"dataset": "pond_conditions", "group_by": ["low_oxygen"],
                           "aggregate": [{"fn": "count"}, {"fn": "avg", "column": "do_mg_l"},
                                         {"fn": "max", "column": "water_temp_c"}],
                           "order_by": {"column": "count", "desc": True}}),
    ("test_ops", "query", {"dataset": "test_capacity_plan", "group_by": ["product_id"],
                           "aggregate": [{"fn": "sum", "column": "capacity_gap_hours"},
                                         {"fn": "min", "column": "material_cover_ratio"}],
                           "order_by": {"column": "product_id"}}),
    ("test_ops", "query", {"dataset": "test_capacity_plan",
                           "where": [{"column": "capacity_gap_hours", "op": "<", "value": 0},
                                     {"column": "product_id", "op": "=", "value": "PA-100"}],
                           "aggregate": [{"fn": "count"}]}),
    ("materials_supplier", "query", {"dataset": "test_capacity_plan", "select": ["tester_hours"]}),
    ("feed_partner", "query", {"dataset": "pond_conditions", "limit": 3}),
    ("pond_ops", "query", {"dataset": "pond_conditions", "aggregate": [{"fn": "median", "column": "ph"}]}),
    # ontology: objects, links, metrics, row rules
    ("pond_ops", "describe_ontology", {}),
    ("feed_partner", "describe_ontology", {}),
    ("materials_supplier", "describe_ontology", {}),
    ("test_ops", "describe_ontology", {}),
    ("pond_ops", "describe_dataset", {"dataset": "pond_conditions", "sample_rows": 1}),
    ("feed_partner", "describe_dataset", {"dataset": "ponds", "sample_rows": 5}),
    ("materials_supplier", "describe_dataset", {"dataset": "products", "sample_rows": 5}),
    ("materials_supplier", "describe_dataset", {"dataset": "test_capacity_plan", "sample_rows": 20}),
    ("pond_ops", "query", {"dataset": "pond_conditions", "group_by": ["pond.farm.farm_name", "pond.species"],
                           "aggregate": [{"metric": "total_feed_kg"}, {"metric": "low_oxygen_intervals"},
                                         {"metric": "avg_dissolved_oxygen"}, {"fn": "max", "column": "pond.area_m2"}]}),
    ("pond_ops", "query", {"dataset": "pond_conditions", "select": ["ts", "pond.species", "pond.farm.region"], "limit": 3}),
    ("feed_partner", "query", {"dataset": "pond_conditions", "group_by": ["pond.species"], "aggregate": [{"metric": "total_feed_kg"}]}),
    ("feed_partner", "query", {"dataset": "pond_conditions", "select": ["pond.farm.region"]}),
    ("feed_partner", "query", {"dataset": "pond_conditions", "aggregate": [{"metric": "avg_dissolved_oxygen"}]}),
    ("feed_partner", "query", {"dataset": "ponds", "select": ["feed_supplier_id"]}),
    ("test_ops", "query", {"dataset": "test_capacity_plan", "group_by": ["product.product_family"],
                           "aggregate": [{"metric": "short_capacity_days"}, {"metric": "total_capacity_gap_hours"},
                                         {"metric": "material_shortage_days"}, {"fn": "count"}],
                           "order_by": {"column": "short_capacity_days", "desc": True}}),
    ("test_ops", "query", {"dataset": "test_capacity_plan", "select": ["ts", "product_id", "product.package"],
                           "where": [{"column": "product.product_family", "op": "=", "value": "RF front-end module"},
                                     {"column": "capacity_gap_hours", "op": "<", "value": "0"}],
                           "order_by": {"column": "ts", "desc": True}, "limit": 4}),
    ("materials_supplier", "query", {"dataset": "test_capacity_plan", "group_by": ["product_id"],
                                     "aggregate": [{"metric": "total_material_needed_units"}, {"metric": "material_shortage_days"}]}),
    ("materials_supplier", "query", {"dataset": "test_capacity_plan", "where": [{"column": "product_id", "op": "=", "value": "PC-310"}],
                                     "aggregate": [{"fn": "count"}, {"metric": "total_material_needed_units"}]}),
    ("materials_supplier", "query", {"dataset": "test_capacity_plan", "aggregate": [{"metric": "short_capacity_days"}]}),
    ("materials_supplier", "query", {"dataset": "test_capacity_plan", "select": ["product.material_supplier_id"]}),
    ("materials_supplier", "query", {"dataset": "products", "select": ["product_id", "package"]}),
    ("pond_ops", "query", {"dataset": "ponds", "aggregate": [{"metric": "total_feed_kg"}]}),
    ("pond_ops", "query", {"dataset": "pond_conditions", "select": ["pond..species"]}),
    # time buckets, extra operators, having
    ("pond_ops", "query", {"dataset": "pond_conditions", "group_by": ["ts:day"], "aggregate": [{"metric": "total_feed_kg"}, {"fn": "min", "column": "do_min_mg_l"}]}),
    ("pond_ops", "query", {"dataset": "pond_conditions", "group_by": [{"column": "ts", "bucket": "hour"}], "aggregate": [{"fn": "avg", "column": "water_temp_c"}],
                           "order_by": {"column": "avg_water_temp_c", "desc": True}, "limit": 5}),
    ("pond_ops", "query", {"dataset": "pond_conditions", "group_by": ["ts:month", "ts:year", "pond.species"], "aggregate": [{"fn": "count"}]}),
    ("test_ops", "query", {"dataset": "test_capacity_plan", "group_by": ["ts:week", "product_id"], "aggregate": [{"metric": "short_capacity_days"}],
                           "having": [{"column": "short_capacity_days", "op": ">", "value": 2}]}),
    ("test_ops", "query", {"dataset": "test_capacity_plan", "group_by": ["product.product_family"], "aggregate": [{"fn": "count"}, {"fn": "sum", "column": "capacity_gap_hours"}],
                           "having": [{"column": "sum_capacity_gap_hours", "op": "between", "values": [-1000, 0]}]}),
    ("test_ops", "query", {"dataset": "test_capacity_plan", "where": [{"column": "product_id", "op": "in", "value": ["PA-100", "PC-310"]},
                                                                     {"column": "ts", "op": "between", "value": ["2026-05-03", "2026-05-09"]}],
                           "select": ["ts", "product_id", "planned_lots"]}),
    ("test_ops", "query", {"dataset": "test_capacity_plan", "where": [{"column": "product_id", "op": "not_in", "values": ["PB-220"]},
                                                                     {"column": "planned_lots", "op": "between", "value": ["3", 6]}],
                           "group_by": ["product_id"], "aggregate": [{"fn": "count"}]}),
    ("test_ops", "query", {"dataset": "products", "where": [{"column": "package", "op": "contains", "value": "qfn"}], "select": ["product_id", "package"]}),
    ("test_ops", "query", {"dataset": "test_capacity_plan", "where": [{"column": "tester_hours", "op": "is_null", "value": "false"}], "aggregate": [{"fn": "count"}]}),
    ("materials_supplier", "query", {"dataset": "test_capacity_plan", "where": [{"column": "product_id", "op": "in", "value": ["PB-220", "PC-310"]}],
                                     "group_by": ["ts:week"], "aggregate": [{"metric": "material_shortage_days"}],
                                     "having": [{"column": "material_shortage_days", "op": ">=", "value": 1}]}),
    ("pond_ops", "query", {"dataset": "pond_conditions", "group_by": ["feed_kg:day"], "aggregate": [{"fn": "count"}]}),
    ("pond_ops", "query", {"dataset": "pond_conditions", "group_by": ["ts:fortnight"], "aggregate": [{"fn": "count"}]}),
    ("test_ops", "query", {"dataset": "test_capacity_plan", "where": [{"column": "planned_lots", "op": "contains", "value": "3"}]}),
    ("test_ops", "query", {"dataset": "test_capacity_plan", "where": [{"column": "product_id", "op": "in", "value": []}]}),
    ("test_ops", "query", {"dataset": "test_capacity_plan", "where": [{"column": "product_id", "op": "between", "value": ["a"]}]}),
    ("test_ops", "query", {"dataset": "test_capacity_plan", "where": [{"column": "product_id", "op": "is_null", "value": "maybe"}]}),
    ("test_ops", "query", {"dataset": "test_capacity_plan", "where": [{"column": "product_id", "op": "like", "value": "x"}]}),
    ("test_ops", "query", {"dataset": "test_capacity_plan", "having": [{"column": "count", "op": ">", "value": 1}]}),
    ("test_ops", "query", {"dataset": "test_capacity_plan", "group_by": ["product_id"], "aggregate": [{"fn": "count"}],
                           "having": [{"column": "product_id", "op": ">", "value": 1}]}),
    ("test_ops", "query", {"dataset": "test_capacity_plan", "group_by": ["product_id"], "aggregate": [{"fn": "count"}],
                           "having": [{"column": "count", "op": ">", "value": "lots"}]}),
]


def python_call(gate_for, client, tool, args):
    gate = gate_for(client)
    try:
        if tool == "list_datasets":
            return {"result": gate.list_datasets()}
        if tool == "describe_dataset":
            return {"result": gate.describe_dataset(args["dataset"], args.get("sample_rows", 5))}
        if tool == "get_data_quality":
            return {"result": gate.get_data_quality(args["dataset"])}
        if tool == "describe_ontology":
            return {"result": gate.describe_ontology()}
        spec = dict(args)
        return {"result": gate.query(spec.pop("dataset"), **spec)}
    except (NotFound, QueryError) as exc:
        return {"error": str(exc)}


def close(a, b):
    if isinstance(a, float) or isinstance(b, float):
        return isinstance(a, (int, float)) and isinstance(b, (int, float)) and math.isclose(a, b, abs_tol=1e-4)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(close(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(close(x, y) for x, y in zip(a, b))
    return a == b


def test_js_gate_matches_python_gate(gate_for):
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    for script in ("examples/make_demo_data.py", "scripts/build_site_data.py"):
        subprocess.run([sys.executable, str(ROOT / script)], check=True, cwd=ROOT, env=env, capture_output=True)
    payload = json.dumps([[f"demo_{c}_key", t, a] for c, t, a in CALLS])
    js = json.loads(subprocess.run(["node", str(ROOT / "tests/js_runner.mjs")], input=payload,
                                   capture_output=True, text=True, check=True).stdout)
    for (client, tool, args), js_out in zip(CALLS, js):
        py_out = python_call(gate_for, client, tool, args)
        assert close(py_out, js_out), f"{client} {tool} {args}\npy: {py_out}\njs: {js_out}"
