"""Command line: `datagate serve` and `datagate hash-key`."""

from __future__ import annotations

import argparse
import os
import secrets
import sys

from .catalog import CatalogError, hash_key, load_catalog
from .server import AuthError, build_gate, build_server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="datagate")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the MCP server over stdio")
    serve.add_argument("--catalog", default=os.environ.get("DATAGATE_CATALOG", "catalog.yaml"))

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

    try:
        catalog = load_catalog(args.catalog)
        gate = build_gate(catalog, os.environ.get("DATAGATE_API_KEY"))
    except (CatalogError, AuthError) as exc:
        print(f"datagate: {exc}", file=sys.stderr)
        return 1
    build_server(gate).run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
