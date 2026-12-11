"""Time buckets, the extra filter operators, and `having`."""

import pytest

from datagate.gate import QueryError
from datagate.query import bucket_sql


# ---------- time buckets ----------

def test_group_by_day_matches_filtering_each_day(gate_for):
    g = gate_for("pond_ops")
    by_day = g.query("pond_conditions", group_by=["ts:day"], aggregate=[{"metric": "total_feed_kg"}, {"fn": "count"}])["rows"]
    assert [r["ts_day"] for r in by_day] == ["2026-06-01", "2026-06-02"]
    assert all(r["count"] == 96 for r in by_day)           # 96 fifteen-minute readings a day
    day1 = g.query("pond_conditions", where=[{"column": "ts", "op": "between", "value": ["2026-06-01", "2026-06-01T23:59:59"]}],
                   aggregate=[{"fn": "sum", "column": "feed_kg"}])["rows"][0]["sum_feed_kg"]
    assert by_day[0]["total_feed_kg"] == day1


def test_object_and_short_forms_are_the_same(gate_for):
    g = gate_for("test_ops")
    a = g.query("test_capacity_plan", group_by=[{"column": "ts", "bucket": "week"}], aggregate=[{"fn": "count"}])
    b = g.query("test_capacity_plan", group_by=["ts:week"], aggregate=[{"fn": "count"}])
    assert a == b


def test_weeks_start_on_monday(gate_for):
    rows = gate_for("test_ops").query("test_capacity_plan", group_by=["ts:week"], aggregate=[{"fn": "count"}])["rows"]
    # 2026-05-01 is a Friday: its week starts Monday 2026-04-27 and holds Fri-Sun for 3 products
    assert rows[0] == {"ts_week": "2026-04-27", "count": 9}
    assert all(r["count"] == 21 for r in rows[1:-1])


@pytest.mark.parametrize("bucket, first", [("hour", "2026-06-01 00:00"), ("month", "2026-06"), ("year", "2026")])
def test_other_buckets(gate_for, bucket, first):
    rows = gate_for("pond_ops").query("pond_conditions", group_by=[f"ts:{bucket}"], aggregate=[{"fn": "count"}])["rows"]
    assert rows[0][f"ts_{bucket}"] == first


def test_buckets_need_a_time_column_and_a_known_bucket(gate_for):
    g = gate_for("pond_ops")
    with pytest.raises(QueryError, match="date or timestamp"):
        g.query("pond_conditions", group_by=["feed_kg:day"], aggregate=[{"fn": "count"}])
    with pytest.raises(QueryError, match="Unknown bucket 'fortnight'"):
        g.query("pond_conditions", group_by=["ts:fortnight"], aggregate=[{"fn": "count"}])
    with pytest.raises(QueryError, match="Unknown column"):
        gate_for("feed_partner").query("pond_conditions", group_by=["nope:day"], aggregate=[{"fn": "count"}])


def test_duckdb_week_sql_uses_date_trunc():
    assert "DATE_TRUNC('week'" in bucket_sql('t0."ts"', "week", "duckdb")
    assert "weekday 0" in bucket_sql('t0."ts"', "week", "sqlite")


# ---------- operators ----------

def test_in_and_not_in(gate_for):
    g = gate_for("test_ops")
    count = lambda op, v: g.query("test_capacity_plan", where=[{"column": "product_id", "op": op, "value": v}],
                                  aggregate=[{"fn": "count"}])["rows"][0]["count"]
    assert count("in", ["PA-100", "PC-310"]) == 60
    assert count("not_in", ["PA-100", "PC-310"]) == 30
    assert count("in", ["nope"]) == 0


def test_values_key_works_like_value(gate_for):
    g = gate_for("test_ops")
    a = g.query("test_capacity_plan", where=[{"column": "planned_lots", "op": "between", "value": [3, 5]}], aggregate=[{"fn": "count"}])
    b = g.query("test_capacity_plan", where=[{"column": "planned_lots", "op": "between", "values": ["3", "5"]}], aggregate=[{"fn": "count"}])
    assert a == b and a["rows"][0]["count"] > 0


def test_contains_is_case_insensitive_and_text_only(gate_for):
    g = gate_for("test_ops")
    rows = g.query("products", where=[{"column": "product_family", "op": "contains", "value": "POWER"}], select=["product_id"])["rows"]
    assert [r["product_id"] for r in rows] == ["PA-100", "PB-220"]
    with pytest.raises(QueryError, match="text columns"):
        g.query("test_capacity_plan", where=[{"column": "planned_lots", "op": "contains", "value": "3"}])


def test_is_null(gate_for):
    g = gate_for("test_ops")
    for value in (True, "true"):
        assert g.query("test_capacity_plan", where=[{"column": "tester_hours", "op": "is_null", "value": value}],
                       aggregate=[{"fn": "count"}])["rows"] == [{"count": 0}]
    assert g.query("test_capacity_plan", where=[{"column": "tester_hours", "op": "is_null", "value": False}],
                   aggregate=[{"fn": "count"}])["rows"] == [{"count": 90}]


@pytest.mark.parametrize("op, value, message", [
    ("in", [], "list of 1 to 100"),
    ("in", "PA-100", "list of 1 to 100"),
    ("in", ["PA-100", None], "without nulls"),
    ("in", ["x"] * 101, "list of 1 to 100"),
    ("between", ["a"], "two values"),
    ("is_null", "maybe", "true or false"),
    ("contains", "", "non-empty"),
    ("like", "x", "Unknown operator 'like'"),
])
def test_bad_operator_values(gate_for, op, value, message):
    with pytest.raises(QueryError, match=message):
        gate_for("test_ops").query("test_capacity_plan", where=[{"column": "product_id", "op": op, "value": value}])


def test_in_respects_row_rules(gate_for):
    out = gate_for("materials_supplier").query("test_capacity_plan", where=[{"column": "product_id", "op": "in", "value": ["PB-220", "PC-310"]}],
                                               group_by=["product_id"], aggregate=[{"fn": "count"}])
    assert out["rows"] == [{"product_id": "PB-220", "count": 30}]


def test_list_values_are_bound_not_pasted(gate_for):
    evil = ["PA-100') OR 1=1 --", "x\"; DROP TABLE products; --"]
    out = gate_for("test_ops").query("test_capacity_plan", where=[{"column": "product_id", "op": "in", "value": evil}], aggregate=[{"fn": "count"}])
    assert out["rows"] == [{"count": 0}]


# ---------- having ----------

def test_having_filters_groups(gate_for):
    g = gate_for("test_ops")
    rows = g.query("test_capacity_plan", group_by=["product_id"], aggregate=[{"metric": "short_capacity_days"}],
                   having=[{"column": "short_capacity_days", "op": ">=", "value": 12}])["rows"]
    assert rows == [{"product_id": "PB-220", "short_capacity_days": 14}]
    rows = g.query("test_capacity_plan", group_by=["product_id"], aggregate=[{"fn": "count"}, {"fn": "avg", "column": "planned_lots"}],
                   having=[{"column": "count", "op": "=", "value": "30"}, {"column": "avg_planned_lots", "op": "between", "value": [0, 1000]}])["rows"]
    assert len(rows) == 3


def test_having_with_metric_params_keeps_parameters_in_order(gate_for):
    # metric CASE WHEN params appear in SELECT and again in HAVING; mixed with where and row rules
    rows = gate_for("materials_supplier").query(
        "test_capacity_plan", where=[{"column": "planned_lots", "op": ">", "value": 0}], group_by=["product_id"],
        aggregate=[{"metric": "material_shortage_days"}], having=[{"column": "material_shortage_days", "op": ">", "value": 1}])["rows"]
    assert rows == [{"product_id": "PB-220", "material_shortage_days": 4}]


@pytest.mark.parametrize("having, message", [
    ([{"column": "product_id", "op": ">", "value": 1}], "aggregate result"),
    ([{"column": "count", "op": "in", "value": [1]}], "Unknown operator 'in'"),
    ([{"column": "count", "op": ">", "value": "lots"}], "must be numbers"),
    ([{"column": "count", "op": ">", "value": True}], "must be numbers"),
    ([{"column": "count", "op": "between", "value": [1]}], "must be numbers"),
])
def test_bad_having(gate_for, having, message):
    with pytest.raises(QueryError, match=message):
        gate_for("test_ops").query("test_capacity_plan", group_by=["product_id"], aggregate=[{"fn": "count"}], having=having)


def test_having_needs_aggregate(gate_for):
    with pytest.raises(QueryError, match="add 'aggregate'"):
        gate_for("test_ops").query("test_capacity_plan", having=[{"column": "count", "op": ">", "value": 1}])
