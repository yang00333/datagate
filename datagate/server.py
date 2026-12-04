"""MCP server: exposes the Gate's methods as agent tools.

v1 runs over stdio: each agent launches its own server process with its own API key,
so one process == one client. Multi-client HTTP serving comes later.
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .backends import open_backend
from .catalog import Catalog
from .gate import Gate, NotFound

INSTRUCTIONS = (
    "datagate gives you read-only access to curated datasets. "
    "Call list_datasets first, then describe_dataset to see columns and sample rows. "
    "Call get_data_quality before relying on a dataset, and mention any failed checks or "
    "held-back rows to the user."
)


class AuthError(PermissionError):
    pass


def build_gate(catalog: Catalog, api_key: str | None) -> Gate:
    if not api_key:
        raise AuthError("Set DATAGATE_API_KEY to the key you were given.")
    client = catalog.client_for_key(api_key)
    if client is None:
        raise AuthError("DATAGATE_API_KEY does not match any client in the catalog.")
    return Gate(catalog, client, open_backend(catalog.backend))


def build_server(gate: Gate) -> MCPServer:
    server = MCPServer(name="datagate", instructions=INSTRUCTIONS)

    @server.tool()
    def list_datasets() -> list[dict[str, Any]]:
        """List the datasets you can access, with a short description and update frequency."""
        return gate.list_datasets()

    @server.tool()
    def describe_dataset(dataset: str, sample_rows: int = 5) -> dict[str, Any]:
        """Show a dataset's columns (name, type, meaning), row count, and a few sample rows.

        Args:
            dataset: dataset name from list_datasets
            sample_rows: how many example rows to include (0-20)
        """
        try:
            return gate.describe_dataset(dataset, sample_rows)
        except NotFound as exc:
            # ToolError messages reach the agent; other exceptions are hidden as crashes
            raise ToolError(str(exc)) from None

    @server.tool()
    def get_data_quality(dataset: str) -> dict[str, Any]:
        """How far to trust a dataset: when it was last validated, which checks passed,
        and how many rows were held back and why.

        Args:
            dataset: dataset name from list_datasets
        """
        try:
            return gate.get_data_quality(dataset)
        except NotFound as exc:
            raise ToolError(str(exc)) from None

    return server
