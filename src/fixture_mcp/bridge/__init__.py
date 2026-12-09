"""MCP bridge: runs on the PC between agents/test runners and the board."""

from fixture_mcp.bridge.dispatcher import Dispatcher
from fixture_mcp.bridge.journal import Journal, new_run_id

__all__ = ["Dispatcher", "Journal", "new_run_id"]
