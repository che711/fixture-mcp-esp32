"""`fixture serve` as a separate process, the way an MCP client (agent, IDE) starts it."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

from fixture_mcp.bridge import Journal
from tests.conftest import ROOT

pytestmark = pytest.mark.sim_only


async def test_serve_over_stdio(tmp_path: Path) -> None:
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "fixture_mcp", "serve", "--time-scale", "0.05", "--journal-dir", str(tmp_path)],
        cwd=str(ROOT),
    )
    async with Client(server) as client:
        names = {t.name for t in (await client.list_tools()).tools}
        on = await client.call_tool("relay_set", {"relay": 0, "state": "on"})
        refused = await client.call_tool("gpio_set", {"pin": 46, "level": 1})

    assert "relay_set" in names and "relay_toggle" not in names
    assert on.structured_content["changed"] is True
    assert json.loads(refused.content[0].text)["error"]["code"] == "NOT_ALLOWED"

    (journal_path,) = tmp_path.glob("*.jsonl")
    records = Journal.read(journal_path)
    assert records[0]["type"] == "run_start" and records[-1]["type"] == "run_end"
    assert [r["tool"] for r in records if r["type"] == "call"] == ["relay_set", "gpio_set"]
