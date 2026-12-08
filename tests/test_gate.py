import asyncio
import json

import pytest

from datagate.gate import MAX_SAMPLE_ROWS, NotFound
from datagate.server import AuthError, build_gate, build_server


def test_list_only_shows_entitled_datasets(gate_for):
    assert [d["name"] for d in gate_for("test_ops").list_datasets()] == ["test_capacity_plan", "products"]
    assert [d["name"] for d in gate_for("feed_partner").list_datasets()] == ["pond_conditions", "ponds"]


def test_describe_hides_columns_the_client_cannot_see(gate_for):
    info = gate_for("materials_supplier").describe_dataset("test_capacity_plan", sample_rows=3)
    names = [c["name"] for c in info["columns"]]
    assert "tester_hours" not in names and "capacity_gap_hours" not in names
    assert "material_cover_ratio" in names
    for row in info["sample_rows"]:
        assert set(row) == set(names)
    assert info["row_count"] == 60          # row rule: only MS-1's products (PA-100, PB-220), not PC-310
    assert info["row_access"] == "only the rows you are entitled to"


def test_agriculture_rows_come_from_the_pipeline_output(gate_for):
    info = gate_for("pond_ops").describe_dataset("pond_conditions", sample_rows=1)
    assert info["row_count"] == 192
    assert info["sample_rows"][0]["pond_id"] == "P1"
    assert isinstance(info["sample_rows"][0]["do_mg_l"], float)


def test_unentitled_and_missing_datasets_look_the_same(gate_for):
    gate = gate_for("feed_partner")
    with pytest.raises(NotFound) as a:
        gate.describe_dataset("test_capacity_plan")
    with pytest.raises(NotFound) as b:
        gate.describe_dataset("does_not_exist")
    assert str(a.value).replace("test_capacity_plan", "X") == str(b.value).replace("does_not_exist", "X")


def test_quality_report_is_summarized(gate_for):
    q = gate_for("test_ops").get_data_quality("test_capacity_plan")
    assert q["status"] == "success"
    assert q["validated_at"] == "2026-05-31T06:00:00"
    assert q["all_checks_passed"] is True
    assert q["held_back"]["source_reasons"] == {"inventory_not_negative": 1, "duplicate:ts,product_id": 1}
    assert q["held_back"]["delivery_reasons"] == {"known_product": 1}


def test_quality_respects_entitlements(gate_for):
    with pytest.raises(NotFound):
        gate_for("feed_partner").get_data_quality("test_capacity_plan")


def test_sample_rows_are_capped(gate_for):
    gate = gate_for("pond_ops")
    assert len(gate.describe_dataset("pond_conditions", sample_rows=10_000)["sample_rows"]) == MAX_SAMPLE_ROWS
    assert gate.describe_dataset("pond_conditions", sample_rows=-5)["sample_rows"] == []


def test_auth(catalog):
    with pytest.raises(AuthError):
        build_gate(catalog, None)
    with pytest.raises(AuthError):
        build_gate(catalog, "not-a-key")
    assert build_gate(catalog, "demo_feed_partner_key").client.name == "feed_partner"


def test_mcp_tools_end_to_end(catalog):
    gate = build_gate(catalog, "demo_feed_partner_key")
    server = build_server(gate)

    async def run():
        tools = {t.name for t in await server.list_tools()}
        assert tools == {"list_datasets", "describe_dataset", "describe_ontology", "get_data_quality", "query"}
        return (
            await server.call_tool("describe_dataset", {"dataset": "pond_conditions", "sample_rows": 2}),
            await server.call_tool("get_data_quality", {"dataset": "pond_conditions"}),
        )

    described, quality = asyncio.run(run())
    text = json.dumps(described, default=str)
    assert "feed_kg" in text and "do_mg_l" not in text
    assert "freshness" in json.dumps(quality, default=str)
    gate.backend.close()


def test_not_found_message_reaches_the_agent(catalog):
    from mcp.server.mcpserver.exceptions import ToolError

    gate = build_gate(catalog, "demo_feed_partner_key")
    server = build_server(gate)
    with pytest.raises(ToolError, match="No dataset named 'test_capacity_plan'"):
        asyncio.run(server.call_tool("get_data_quality", {"dataset": "test_capacity_plan"}))
    gate.backend.close()
