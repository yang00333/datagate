"""Serve datagate to many clients from one process over Streamable HTTP (remote MCP).

Each request carries the client's key as `Authorization: Bearer <key>`. The key is hashed and
looked up in the catalog, and the request goes to that client's own MCP server, so what a
request can see is decided by its key every time. Unknown or missing keys get 401 before any
MCP code runs.

    datagate serve --http --catalog catalog.yaml --port 8000
    # clients connect to http://<host>:8000/mcp with their key

Put it behind HTTPS (a reverse proxy, or a platform that terminates TLS) before giving keys out.
"""

from __future__ import annotations

import contextlib
import json
from dataclasses import dataclass
from typing import Any, Callable

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from .backends import Backend, open_backend
from .catalog import Catalog, hash_key
from .gate import Gate
from .server import build_server

LOCAL_HOSTS = ["127.0.0.1:*", "localhost:*", "[::1]:*"]


@dataclass
class _Client:
    name: str
    server: MCPServer
    app: Any


async def _send_json(send: Callable, status: int, body: dict[str, Any], headers: list[tuple[bytes, bytes]] = ()) -> None:
    data = json.dumps(body).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode()),
                            (b"cache-control", b"no-store"), *headers]})
    await send({"type": "http.response.body", "body": data})


def _bearer(scope: dict[str, Any]) -> str:
    for name, value in scope.get("headers", []):
        if name == b"authorization":
            text = value.decode("latin-1").strip()
            return text[7:].strip() if text[:7].lower() == "bearer " else ""
    return ""


def build_http_app(catalog: Catalog, *, path: str = "/mcp", allowed_hosts: list[str] | None = None,
                   audit: Callable[[dict[str, Any]], None] | None = None,
                   backend: Backend | None = None) -> Callable:
    """Return an ASGI app serving every client in the catalog at `path`."""
    backend = backend or open_backend(catalog.backend)
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=LOCAL_HOSTS + list(allowed_hosts or []),
        allowed_origins=[f"http://{h}" for h in LOCAL_HOSTS] + [f"https://{h}" for h in allowed_hosts or []],
    )
    clients: dict[str, _Client] = {}
    for client in catalog.clients.values():
        server = build_server(Gate(catalog, client, backend), audit=audit)
        app = server.streamable_http_app(streamable_http_path=path, stateless_http=True, json_response=True,
                                         transport_security=security)
        clients[client.api_key_sha256] = _Client(client.name, server, app)

    stack: contextlib.AsyncExitStack | None = None

    async def app(scope: dict[str, Any], receive: Callable, send: Callable) -> None:
        nonlocal stack
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    try:
                        stack = contextlib.AsyncExitStack()
                        for c in clients.values():
                            await stack.enter_async_context(c.server.session_manager.run())
                    except Exception as exc:  # pragma: no cover - startup failure is reported to the server
                        await send({"type": "lifespan.startup.failed", "message": str(exc)})
                        return
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    if stack is not None:
                        await stack.aclose()
                    backend.close()
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] != "http":
            return
        if scope["path"] == "/health":
            await _send_json(send, 200, {"ok": True})
            return
        if scope["path"].rstrip("/") != path.rstrip("/"):
            await _send_json(send, 404, {"error": f"Not found. The MCP endpoint is {path}."})
            return
        key = _bearer(scope)
        client = clients.get(hash_key(key)) if key else None
        if client is None:
            await _send_json(send, 401, {"error": "Missing or unknown API key. Send it as: Authorization: Bearer <key>"},
                             [(b"www-authenticate", b'Bearer realm="datagate"')])
            return
        await client.app(scope, receive, send)

    return app
