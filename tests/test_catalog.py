from pathlib import Path

import pytest

from datagate.catalog import CatalogError, parse_catalog

BASE = {
    "backend": {"type": "sqlite", "path": "x.sqlite"},
    "datasets": {"t": {"columns": {"a": {"type": "int"}, "b": {"type": "text"}}}},
}


def with_clients(clients):
    return {**BASE, "clients": clients}


def test_example_catalog_loads(catalog):
    assert set(catalog.datasets) == {"pond_conditions", "test_capacity_plan", "farms", "ponds", "products"}
    assert set(catalog.clients) == {"pond_ops", "feed_partner", "test_ops", "materials_supplier"}
    assert catalog.clients["feed_partner"].entitlements["pond_conditions"] == (
        "ts", "pond_id", "water_temp_c", "feed_kg",
    )
    assert len(catalog.clients["pond_ops"].entitlements["pond_conditions"]) == 10


def test_quality_paths_resolve_relative_to_catalog(catalog, catalog_path):
    q = catalog.datasets["pond_conditions"].quality
    assert q.profile == "analytics_dashboard"
    assert q.report == catalog_path.parent / "foundations/aquaculture/run_report.json"
    assert q.report.exists()


def test_key_lookup(catalog):
    assert catalog.client_for_key("demo_test_ops_key").name == "test_ops"
    assert catalog.client_for_key("wrong") is None


def test_backend_path_is_relative_to_catalog():
    cat = parse_catalog(BASE, base_dir=Path("/srv/data"))
    assert cat.backend.path == Path("/srv/data/x.sqlite")


def test_column_order_follows_catalog_not_grant():
    cat = parse_catalog(
        with_clients({"c": {"api_key_sha256": "h", "datasets": {"t": {"columns": ["b", "a"]}}}}),
        Path("."),
    )
    assert cat.clients["c"].entitlements["t"] == ("a", "b")


@pytest.mark.parametrize(
    "raw, message",
    [
        ({"datasets": {}}, "backend"),
        ({**BASE, "backend": {"type": "oracle", "path": "x"}}, "duckdb' or 'sqlite"),
        (with_clients({"c": {"api_key_sha256": "h", "datasets": {"nope": {}}}}), "unknown dataset"),
        (with_clients({"c": {"api_key_sha256": "h", "datasets": {"t": {"columns": ["zzz"]}}}}), "unknown columns"),
        (with_clients({"c": {"datasets": {}}}), "api_key_sha256"),
        (with_clients({"c": {"api_key_sha256": "h"}, "d": {"api_key_sha256": "H"}}), "already used"),
        ({**BASE, "datasets": {"t": {"columns": {"a": {"type": "int"}}, "quality": {"report": "r.json"}}}}, "profile"),
    ],
)
def test_bad_catalogs_are_rejected(raw, message):
    with pytest.raises(CatalogError, match=message):
        parse_catalog(raw, Path("."))


def test_every_demo_client_key_follows_the_documented_pattern(catalog):
    for name in catalog.clients:
        assert catalog.client_for_key(f"demo_{name}_key").name == name
