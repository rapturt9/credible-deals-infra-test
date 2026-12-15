#!/usr/bin/env python3
"""Direct entrypoint for the Credible AI Deals MCP server (stdio or HTTP)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Allow running `python3 mcp/server.py` directly from a fresh clone without pip install
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from credible_deals_infra.mcp_server import run_http_server, run_stdio_server


def main() -> None:
    parser = argparse.ArgumentParser(description="Credible AI Deals MCP Server")
    parser.add_argument("--repo", default=".", help="Path to deals repository root (default: .)")
    parser.add_argument("--priv-key", default=None, help="Path to Ed25519 private key PEM (default: outside git)")
    parser.add_argument("--transport", choices=("stdio", "http"), default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    pk = Path(args.priv_key) if args.priv_key else None
    if args.transport == "http":
        run_http_server(Path(args.repo), host=args.host, port=args.port, priv_key_path=pk)
    else:
        run_stdio_server(Path(args.repo), priv_key_path=pk)


if __name__ == "__main__":
    main()
