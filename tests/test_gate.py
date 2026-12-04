import asyncio
import json

import pytest

from datagate.gate import MAX_SAMPLE_ROWS, NotFound
from datagate.server import AuthError, build_gate, build_server


def test_list_only_shows_entitled_datasets(gate_for):
    names = [d["name"] for d in gate_for("greenfield_research").list_datasets()]
    assert names == ["weather_daily"]


def test_describe_hides_columns_the_client_cannot_see(gate_for):
    info = gate_for("acme_foods").describe_dataset("crop_yields", sample_rows=3)
    assert [c["name"] for c in info["columns"]] == ["month", "region", "crop", "yield_t_ha"]
    assert len(info["sample_rows"]) == 3
    for row in info["sample_rows"]:
        assert "farm_id" not in row
    assert info["row_count"] == 144


def test_unentitled_and_missing_datasets_look_the_same(gate_for):
    gate = gate_for("greenfield_research")
    with pytest.raises(NotFound) as a:
        gate.describe_dataset("crop_yields")
    with pytest.raises(NotFound) as b:
        gate.describe_dataset("does_not_exist")
    assert str(a.value).replace("crop_yields", "X") == str(b.value).replace("does_not_exist", "X")


def test_sample_rows_are_capped(gate_for):
    info = gate_for("acme_foods").describe_dataset("weather_daily", sample_rows=10_000)
    assert len(info["sample_rows"]) == MAX_SAMPLE_ROWS
    assert gate_for("acme_foods").describe_dataset("weather_daily", sample_rows=-5)["sample_rows"] == []


def test_auth(catalog):
    with pytest.raises(AuthError):
        build_gate(catalog, None)
    with pytest.raises(AuthError):
        build_gate(catalog, "not-a-key")
    assert build_gate(catalog, "demo_acme_key").client.name == "acme_foods"


def test_mcp_tools_end_to_end(catalog):
    gate = build_gate(catalog, "demo_acme_key")
    server = build_server(gate)

    async def run():
        tools = {t.name for t in await server.list_tools()}
        assert tools == {"list_datasets", "describe_dataset"}
        result = await server.call_tool("describe_dataset", {"dataset": "crop_yields", "sample_rows": 2})
        return result

    result = asyncio.run(run())
    text = json.dumps(result, default=str)
    assert "yield_t_ha" in text
    assert "farm_id" not in text
    gate.backend.close()


def test_not_found_message_reaches_the_agent(catalog):
    from mcp.server.mcpserver.exceptions import ToolError

    gate = build_gate(catalog, "demo_greenfield_key")
    server = build_server(gate)
    with pytest.raises(ToolError, match="No dataset named 'crop_yields'"):
        asyncio.run(server.call_tool("describe_dataset", {"dataset": "crop_yields"}))
    gate.backend.close()
