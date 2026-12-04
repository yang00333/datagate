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
    assert set(catalog.datasets) == {"crop_yields", "weather_daily"}
    assert catalog.clients["acme_foods"].entitlements["crop_yields"] == (
        "month", "region", "crop", "yield_t_ha",
    )
    assert catalog.clients["acme_foods"].entitlements["weather_daily"] == (
        "day", "region", "rain_mm", "temp_max_c",
    )


def test_key_lookup(catalog):
    assert catalog.client_for_key("demo_acme_key").name == "acme_foods"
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
    ],
)
def test_bad_catalogs_are_rejected(raw, message):
    with pytest.raises(CatalogError, match=message):
        parse_catalog(raw, Path("."))
