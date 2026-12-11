"""Remote MCP: one HTTP server, many clients, the bearer key decides what each request sees."""

import asyncio
import json
import socket
import threading
import time

import httpx2
import pytest
import uvicorn
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from datagate.http import build_http_app
from datagate.server import AuditLog


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def served(catalog, tmp_path):
    """Run the HTTP app in a background thread; yield (base_url, audit_path)."""
    audit_path = tmp_path / "audit.jsonl"
    app = build_http_app(catalog, audit=AuditLog(audit_path))
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not server.started:
        assert time.time() < deadline, "server did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", audit_path
    server.should_exit = True
    thread.join(timeout=10)


async def _session_calls(url: str, key: str, calls: list[tuple[str, dict]]):
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {key}"}, timeout=20) as http:
        async with streamable_http_client(f"{url}/mcp", http_client=http) as (read, write, *_):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = sorted(t.name for t in (await session.list_tools()).tools)
                results = [await session.call_tool(name, args) for name, args in calls]
                return tools, results


def _payload(result) -> dict:
    if result.structured_content is not None:
        data = result.structured_content
        return data.get("result", data) if isinstance(data, dict) else data
    return json.loads(result.content[0].text)


def test_two_clients_on_one_server_see_different_data(served):
    url, _ = served
    query = ("query", {"dataset": "test_capacity_plan", "group_by": ["product_id"], "aggregate": [{"fn": "count"}]})

    tools, (ops_rows,) = asyncio.run(_session_calls(url, "demo_test_ops_key", [query]))
    assert tools == ["describe_dataset", "describe_ontology", "get_data_quality", "list_datasets", "query"]
    assert [r["product_id"] for r in _payload(ops_rows)["rows"]] == ["PA-100", "PB-220", "PC-310"]

    _, (supplier_rows, hidden) = asyncio.run(_session_calls(url, "demo_materials_supplier_key", [
        query, ("query", {"dataset": "test_capacity_plan", "select": ["tester_hours"]})]))
    assert [r["product_id"] for r in _payload(supplier_rows)["rows"]] == ["PA-100", "PB-220"]   # row rule
    assert hidden.is_error and "Unknown column 'tester_hours'" in hidden.content[0].text          # column grant


def test_dataset_outside_the_grant_is_refused(served):
    url, _ = served
    _, (res,) = asyncio.run(_session_calls(url, "demo_feed_partner_key", [("describe_dataset", {"dataset": "products"})]))
    assert res.is_error and "No dataset named 'products'" in res.content[0].text


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic demo_test_ops_key"}])
def test_missing_or_wrong_key_gets_401_before_mcp(served, headers):
    url, _ = served
    r = httpx2.post(f"{url}/mcp", headers={**headers, "content-type": "application/json", "accept": "application/json, text/event-stream"},
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 401
    assert "Bearer" in r.headers["www-authenticate"]


def test_health_and_unknown_paths(served):
    url, _ = served
    assert httpx2.get(f"{url}/health").json() == {"ok": True}
    assert httpx2.get(f"{url}/elsewhere", headers={"Authorization": "Bearer demo_test_ops_key"}).status_code == 404


def test_foreign_host_header_is_rejected(served):
    url, _ = served
    r = httpx2.post(f"{url}/mcp", headers={"Authorization": "Bearer demo_test_ops_key", "Host": "evil.example",
                                           "content-type": "application/json", "accept": "application/json, text/event-stream"},
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code in (400, 403, 421)


def test_audit_log_records_every_call_with_the_client(served):
    url, audit_path = served
    asyncio.run(_session_calls(url, "demo_materials_supplier_key", [
        ("query", {"dataset": "test_capacity_plan", "aggregate": [{"fn": "count"}]}),
        ("query", {"dataset": "test_capacity_plan", "select": ["tester_hours"]}),
    ]))
    records = [json.loads(line) for line in audit_path.read_text().splitlines()]
    assert [(r["client"], r["tool"], r["ok"]) for r in records] == [
        ("materials_supplier", "query", True), ("materials_supplier", "query", False)]
    assert records[0]["rows"] == 1 and records[0]["dataset"] == "test_capacity_plan"
    assert "Unknown column" in records[1]["error"]
    assert all("ts" in r and "ms" in r for r in records)
