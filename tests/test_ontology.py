"""The ontology layer: objects, links, shared metrics, and row-level access that follows links."""

import copy

import pytest
import yaml

from datagate.catalog import CatalogError, parse_catalog
from datagate.gate import NotFound, QueryError


# ---------- links: joins only along declared links, only with both ends granted ----------

def test_linked_columns_join_along_declared_links(gate_for):
    out = gate_for("pond_ops").query("pond_conditions", group_by=["pond.farm.farm_name", "pond.species"],
                                     aggregate=[{"fn": "count"}])
    assert out["rows"] == [{"pond.farm.farm_name": "Lakeside Farm", "pond.species": "whiteleg shrimp", "count": 192}]


def test_linked_columns_work_in_select_and_where(gate_for):
    out = gate_for("test_ops").query("test_capacity_plan", select=["ts", "product_id", "product.package"],
                                     where=[{"column": "product.product_family", "op": "=", "value": "RF front-end module"}],
                                     limit=100)
    assert out["row_count"] == 30
    assert {r["product_id"] for r in out["rows"]} == {"PC-310"}
    assert {r["product.package"] for r in out["rows"]} == {"LGA-32"}


def test_link_needs_a_grant_on_the_far_end(gate_for):
    # the feed supplier has no farms grant, so ponds -> farm is not a link it can follow
    with pytest.raises(QueryError, match="Unknown column 'pond.farm.region'"):
        gate_for("feed_partner").query("pond_conditions", select=["pond.farm.region"])


def test_withheld_columns_stay_withheld_through_links(gate_for):
    # the supplier may see products, but not who else supplies them
    with pytest.raises(QueryError, match="Unknown column 'product.material_supplier_id'"):
        gate_for("materials_supplier").query("test_capacity_plan", select=["product.material_supplier_id"])


def test_unknown_link_and_tricky_references_are_refused(gate_for):
    g = gate_for("pond_ops")
    for ref in ["nope.species", "pond.", ".species", "pond..species", "farm.region", "pond.farm.farm_id.x"]:
        with pytest.raises(QueryError):
            g.query("pond_conditions", select=[ref])


# ---------- metrics: defined once in the catalog ----------

def test_metric_matches_the_hand_written_aggregate(gate_for):
    g = gate_for("test_ops")
    by_metric = g.query("test_capacity_plan", group_by=["product_id"],
                        aggregate=[{"metric": "short_capacity_days"}, {"metric": "total_capacity_gap_hours"}],
                        order_by={"column": "product_id"})["rows"]
    for row in by_metric:
        manual = g.query("test_capacity_plan", where=[{"column": "product_id", "op": "=", "value": row["product_id"]},
                                                      {"column": "capacity_gap_hours", "op": "<", "value": 0}],
                         aggregate=[{"fn": "count"}])["rows"][0]["count"]
        assert row["short_capacity_days"] == manual
    assert sum(r["short_capacity_days"] for r in by_metric) > 0


def test_metric_with_a_where_counts_matching_rows_only(gate_for):
    rows = gate_for("pond_ops").query("pond_conditions", aggregate=[{"metric": "low_oxygen_intervals"}, {"fn": "count"}])["rows"]
    assert rows == [{"low_oxygen_intervals": 0, "count": 192}]    # this run had no low-oxygen intervals


def test_metric_hidden_when_it_needs_a_withheld_column(gate_for):
    g = gate_for("materials_supplier")
    with pytest.raises(QueryError, match="Unknown metric 'short_capacity_days'"):
        g.query("test_capacity_plan", aggregate=[{"metric": "short_capacity_days"}])   # needs capacity_gap_hours
    assert [m["name"] for m in g.describe_ontology()["metrics"]] == ["material_shortage_days", "total_material_needed_units"]


def test_metric_must_belong_to_the_queried_dataset(gate_for):
    with pytest.raises(QueryError, match="Unknown metric"):
        gate_for("pond_ops").query("ponds", aggregate=[{"metric": "total_feed_kg"}])


# ---------- row-level access ----------

def test_row_rule_follows_the_link(gate_for):
    g = gate_for("materials_supplier")
    products = g.query("test_capacity_plan", group_by=["product_id"], aggregate=[{"fn": "count"}])["rows"]
    assert products == [{"product_id": "PA-100", "count": 30}, {"product_id": "PB-220", "count": 30}]


def test_hidden_rows_look_like_no_rows(gate_for):
    g = gate_for("materials_supplier")
    out = g.query("test_capacity_plan", where=[{"column": "product_id", "op": "=", "value": "PC-310"}], aggregate=[{"fn": "count"}])
    assert out["rows"] == [{"count": 0}]
    assert g.query("products", select=["product_id"])["rows"] == [{"product_id": "PA-100"}, {"product_id": "PB-220"}]


def test_row_rules_apply_to_samples_and_counts(gate_for):
    info = gate_for("materials_supplier").describe_dataset("test_capacity_plan", 20)
    assert info["row_count"] == 60
    assert all(r["product_id"] != "PC-310" for r in info["sample_rows"])


def test_row_rule_on_a_column_the_client_cannot_read(gate_for):
    # the rule uses feed_supplier_id, which the feed supplier itself can't select
    g = gate_for("feed_partner")
    assert g.query("ponds", aggregate=[{"fn": "count"}])["rows"] == [{"count": 1}]
    with pytest.raises(QueryError):
        g.query("ponds", select=["feed_supplier_id"])


def test_clients_without_row_rules_see_everything(gate_for):
    assert gate_for("test_ops").describe_dataset("test_capacity_plan", 0)["row_count"] == 90
    assert "row_access" not in gate_for("test_ops").describe_dataset("test_capacity_plan", 0)


def test_filter_values_cannot_break_out_of_row_rules(gate_for):
    g = gate_for("materials_supplier")
    for evil in ["PC-310' OR '1'='1", "x) OR (1=1", "PC-310\"; --"]:
        out = g.query("test_capacity_plan", where=[{"column": "product_id", "op": "!=", "value": evil}], aggregate=[{"fn": "count"}])
        assert out["rows"] == [{"count": 60}]


# ---------- describe_ontology ----------

def test_describe_ontology_shows_only_what_the_client_can_use(gate_for):
    onto = gate_for("feed_partner").describe_ontology()
    assert [o["object"] for o in onto["objects"]] == ["Pond reading", "Pond"]
    assert all(o["row_access"] == "only the rows you are entitled to" for o in onto["objects"])
    assert [l["name"] for l in onto["links"]] == ["pond"]           # not farm: no grant
    assert [m["name"] for m in onto["metrics"]] == ["total_feed_kg"]  # the others need withheld columns
    assert "FS-1" not in str(onto) and "feed_supplier_id" not in str(onto)   # the rule's details stay private


def test_describe_dataset_lists_links_and_metrics(gate_for):
    info = gate_for("pond_ops").describe_dataset("pond_conditions", 0)
    assert info["object"] == "Pond reading"
    assert [l["name"] for l in info["links"]] == ["pond"]
    assert {m["name"] for m in info["metrics"]} == {"total_feed_kg", "low_oxygen_intervals", "avg_dissolved_oxygen"}


# ---------- catalog validation ----------

@pytest.fixture
def raw(catalog_path):
    return yaml.safe_load(catalog_path.read_text())


@pytest.mark.parametrize("break_it, message", [
    (lambda r: r["links"].append({"name": "x", "from": "ponds.nope", "to": "farms.farm_id"}), "no column 'nope'"),
    (lambda r: r["links"].append({"name": "x", "from": "ponds.farm_id", "to": "nowhere.id"}), "unknown dataset 'nowhere'"),
    (lambda r: r["links"].append({"name": "farm", "from": "ponds.farm_id", "to": "farms.farm_id"}), "already has a link"),
    (lambda r: r["links"].append({"name": "species", "from": "ponds.farm_id", "to": "farms.farm_id"}), "clashes with a column"),
    (lambda r: r["links"].append({"name": "a.b", "from": "ponds.farm_id", "to": "farms.farm_id"}), "single word"),
    (lambda r: r["metrics"].update(bad={"dataset": "ponds", "fn": "median", "column": "area_m2"}), "fn must be one of"),
    (lambda r: r["metrics"].update(bad={"dataset": "ponds", "fn": "sum"}), "needs a column"),
    (lambda r: r["metrics"].update(bad={"dataset": "ponds", "fn": "count", "where": [{"column": "nope", "value": 1}]}), "no column 'nope'"),
    (lambda r: r["clients"]["feed_partner"]["datasets"]["ponds"].update(rows={"via": "farm", "column": "nope", "value": 1}), "no column 'nope'"),
    (lambda r: r["clients"]["feed_partner"]["datasets"]["ponds"].update(rows={"via": "nolink", "column": "region", "value": 1}), "no link named 'nolink'"),
    (lambda r: r["clients"]["feed_partner"]["datasets"]["ponds"].update(rows={"column": "species", "op": "~", "value": 1}), "unknown operator"),
])
def test_bad_ontology_stops_the_catalog_loading(raw, catalog_path, break_it, message):
    broken = copy.deepcopy(raw)
    break_it(broken)
    with pytest.raises(CatalogError, match=message):
        parse_catalog(broken, catalog_path.parent)


def test_catalog_without_ontology_still_loads(raw, catalog_path):
    plain = copy.deepcopy(raw)
    plain.pop("links"); plain.pop("metrics")
    for c in plain["clients"].values():
        for grant in c["datasets"].values():
            if grant:
                grant.pop("rows", None)
    cat = parse_catalog(plain, catalog_path.parent)
    assert cat.links == {} and cat.metrics == {}


def test_joined_object_hidden_by_its_own_row_rule_comes_back_empty(raw, catalog_path):
    from datagate.backends import open_backend
    from datagate.gate import Gate
    r = copy.deepcopy(raw)
    r["clients"]["test_ops"]["datasets"]["products"] = {"rows": {"column": "material_supplier_id", "value": "MS-1"}}
    cat = parse_catalog(r, catalog_path.parent)
    backend = open_backend(cat.backend)
    try:
        rows = Gate(cat, cat.clients["test_ops"], backend).query(
            "test_capacity_plan", group_by=["product_id", "product.package"], aggregate=[{"fn": "count"}])["rows"]
    finally:
        backend.close()
    by_product = {x["product_id"]: x["product.package"] for x in rows}
    assert by_product == {"PA-100": "QFN-48", "PB-220": "QFN-64", "PC-310": None}   # plan rows kept, product details hidden
