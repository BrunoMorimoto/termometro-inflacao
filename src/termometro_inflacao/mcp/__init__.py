"""FastMCP server exposing deterministic inflation analytics tools to AI clients."""

from __future__ import annotations

from termometro_inflacao.mcp.server import create_mcp_server, mcp, run_mcp_server

__all__ = ["create_mcp_server", "mcp", "run_mcp_server"]
