"""Command line: `datagate serve`, `datagate new-key` and `datagate hash-key`."""

from __future__ import annotations

import argparse
import os
import secrets
import sys

from .catalog import CatalogError, hash_key, load_catalog
from .server import AuditLog, AuthError, build_gate, build_server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="datagate")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the MCP server (stdio for one client, --http for many)")
    serve.add_argument("--catalog", default=os.environ.get("DATAGATE_CATALOG", "catalog.yaml"))
    serve.add_argument("--audit-log", default=os.environ.get("DATAGATE_AUDIT_LOG"),
                       help="append one JSON line per tool call (who, what, when, result) to this file")
    serve.add_argument("--http", action="store_true",
                       help="serve every client over Streamable HTTP; each request sends Authorization: Bearer <key>")
    serve.add_argument("--host", default="127.0.0.1", help="with --http: address to listen on (default 127.0.0.1)")
    serve.add_argument("--port", type=int, default=8000, help="with --http: port (default 8000)")
    serve.add_argument("--allowed-host", action="append", default=[], metavar="HOST",
                       help="with --http: public host name clients use, e.g. data.example.com (repeatable)")

    keygen = sub.add_parser("new-key", help="make a new client API key and its hash")
    keygen.add_argument("--prefix", default="dg")

    hk = sub.add_parser("hash-key", help="print the sha256 of an existing key for catalog.yaml")
    hk.add_argument("key")

    args = parser.parse_args(argv)

    if args.command == "new-key":
        key = f"{args.prefix}_{secrets.token_urlsafe(24)}"
        print(f"key (give this to the client):  {key}")
        print(f"api_key_sha256 (catalog.yaml):  {hash_key(key)}")
        return 0

    if args.command == "hash-key":
        print(hash_key(args.key))
        return 0

    audit = AuditLog(args.audit_log) if args.audit_log else None
    try:
        catalog = load_catalog(args.catalog)
        if args.http:
            import uvicorn

            from .http import build_http_app

            app = build_http_app(catalog, allowed_hosts=args.allowed_host, audit=audit)
            print(f"datagate: serving {len(catalog.clients)} clients at http://{args.host}:{args.port}/mcp", file=sys.stderr)
            uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
            return 0
        gate = build_gate(catalog, os.environ.get("DATAGATE_API_KEY"))
    except (CatalogError, AuthError) as exc:
        print(f"datagate: {exc}", file=sys.stderr)
        return 1
    build_server(gate, audit=audit).run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
