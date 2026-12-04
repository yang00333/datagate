import asyncio

import pytest

from datagate.gate import NotFound, QueryError
from datagate.server import build_gate, build_server


def test_filter_and_select(gate_for):
    out = gate_for("pond_ops").query(
        "pond_conditions",
        select=["ts", "pond_id", "do_min_mg_l"],
        where=[{"column": "do_min_mg_l", "op": "<", "value": 4.8}],
        order_by={"column": "do_min_mg_l"},
        limit=5,
    )
    assert out["rows"] and out["rows"][0]["do_min_mg_l"] == 4.399
    assert set(out["rows"][0]) == {"ts", "pond_id", "do_min_mg_l"}
    mins = [r["do_min_mg_l"] for r in out["rows"]]
    assert mins == sorted(mins)


def test_group_and_aggregate(gate_for):
    out = gate_for("test_ops").query(
        "test_capacity_plan",
        group_by=["product_id"],
        aggregate=[{"fn": "count"}, {"fn": "min", "column": "capacity_gap_hours"}],
        order_by={"column": "product_id"},
    )
    assert [r["product_id"] for r in out["rows"]] == ["PA-100", "PB-220", "PC-310"]
    assert sum(r["count"] for r in out["rows"]) == 90
    assert set(out["rows"][0]) == {"product_id", "count", "min_capacity_gap_hours"}


def test_numeric_strings_are_cast(gate_for):
    gate = gate_for("test_ops")
    a = gate.query("test_capacity_plan", where=[{"column": "capacity_gap_hours", "op": "<", "value": "0"}],
                   aggregate=[{"fn": "count"}])
    b = gate.query("test_capacity_plan", where=[{"column": "capacity_gap_hours", "op": "<", "value": 0}],
                   aggregate=[{"fn": "count"}])
    assert a == b and a["rows"][0]["count"] > 0


def test_hidden_columns_cannot_be_selected_filtered_or_aggregated(gate_for):
    gate = gate_for("materials_supplier")
    for spec in (
        {"select": ["tester_hours"]},
        {"where": [{"column": "capacity_gap_hours", "op": "<", "value": 0}]},
        {"aggregate": [{"fn": "sum", "column": "tester_hours"}]},
        {"group_by": ["units_on_hand"]},
    ):
        with pytest.raises(QueryError, match="Unknown column"):
            gate.query("test_capacity_plan", **spec)


def test_default_select_is_only_granted_columns(gate_for):
    out = gate_for("feed_partner").query("pond_conditions", limit=1)
    assert set(out["rows"][0]) == {"ts", "pond_id", "water_temp_c", "feed_kg"}


def test_limits_and_truncation(gate_for):
    gate = gate_for("pond_ops")
    out = gate.query("pond_conditions", limit=10_000)
    assert out["row_count"] == 100 and out["truncated"] is True
    assert gate.query("pond_conditions", limit=0)["row_count"] == 1


def test_injection_attempts_are_just_values(gate_for):
    out = gate_for("pond_ops").query(
        "pond_conditions", where=[{"column": "pond_id", "op": "=", "value": "P1' OR '1'='1"}]
    )
    assert out["rows"] == []
    with pytest.raises(QueryError):
        gate_for("pond_ops").query("pond_conditions", where=[{"column": "pond_id", "op": "; DROP", "value": 1}])


@pytest.mark.parametrize("spec, msg", [
    ({"aggregate": [{"fn": "median", "column": "ph"}]}, "Unknown aggregate"),
    ({"select": ["ph"], "group_by": ["pond_id"]}, "instead of 'select'"),
    ({"order_by": {"column": "nope"}}, "order_by"),
    ({"where": "pond_id = P1"}, "must be a list"),
    ({"limit": "lots"}, "whole number"),
])
def test_bad_specs_have_helpful_errors(gate_for, spec, msg):
    with pytest.raises(QueryError, match=msg):
        gate_for("pond_ops").query("pond_conditions", **spec)


def test_query_respects_dataset_entitlements(gate_for):
    with pytest.raises(NotFound):
        gate_for("feed_partner").query("test_capacity_plan")


def test_query_over_mcp(catalog):
    gate = build_gate(catalog, "demo_materials_supplier_key")
    server = build_server(gate)
    result = asyncio.run(server.call_tool("query", {
        "dataset": "test_capacity_plan",
        "where": [{"column": "material_cover_ratio", "op": "<", "value": 1}],
        "aggregate": [{"fn": "count"}],
    }))
    assert "count" in str(result)
    gate.backend.close()


def test_booleans_and_gaps(gate_for):
    out = gate_for("pond_ops").query(
        "pond_conditions", where=[{"column": "low_oxygen", "op": "=", "value": False}], aggregate=[{"fn": "count"}]
    )
    assert out["rows"][0]["count"] == 186  # the 6 gap intervals have no value and never match a filter
