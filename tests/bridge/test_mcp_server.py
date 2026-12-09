"""The MCP face of the bridge, through a real MCP client (in-memory transport)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from mcp import Client

from fixture_mcp.bridge import Dispatcher
from fixture_mcp.bridge.backends import SimBackend
from fixture_mcp.bridge.server import build_server
from fixture_mcp.contract import TOOLS
from fixture_mcp.profile import FixtureProfile
from fixture_mcp.sim import DutProfile
from tests.conftest import new_board

pytestmark = pytest.mark.sim_only


@asynccontextmanager
async def mcp_client(profile: FixtureProfile, dut: DutProfile) -> AsyncIterator[tuple[Client, Dispatcher]]:
    # Opened inside the test itself: the MCP client's task group must close in the task that opened it.
    dispatcher = await Dispatcher(SimBackend(new_board(profile, dut)), profile).start()
    try:
        async with Client(build_server(dispatcher)) as client:
            yield client, dispatcher
    finally:
        await dispatcher.stop()


async def test_tools_are_listed_with_the_contract_schemas(profile: FixtureProfile, dut_profile: DutProfile) -> None:
    async with mcp_client(profile, dut_profile) as (client, _):
        listed = {t.name: t for t in (await client.list_tools()).tools}
    assert set(listed) == {n for n, s in TOOLS.items() if s.module in (None, "load")}
    for name, tool in listed.items():
        assert tool.input_schema == TOOLS[name].input_schema()
        assert tool.output_schema == TOOLS[name].output_schema()
        assert tool.description == TOOLS[name].description


async def test_successful_call_returns_structured_content(profile: FixtureProfile, dut_profile: DutProfile) -> None:
    async with mcp_client(profile, dut_profile) as (client, _):
        result = await client.call_tool("relay_set", {"relay": 0, "state": "on"})
    assert result.is_error is False
    assert result.structured_content == {"relay": 0, "state": "on", "changed": True, "guard_mv": 3300}
    assert json.loads(result.content[0].text) == result.structured_content


async def test_refused_call_returns_an_error_object(profile: FixtureProfile, dut_profile: DutProfile) -> None:
    async with mcp_client(profile, dut_profile) as (client, _):
        result = await client.call_tool("gpio_set", {"pin": 0, "level": 1})
    assert result.is_error is True
    error = json.loads(result.content[0].text)["error"]
    assert error["code"] == "NOT_ALLOWED" and error["stage"] == "bridge"
    assert error["details"]["allowed"] == [4, 5]


async def test_unknown_tool_over_mcp(profile: FixtureProfile, dut_profile: DutProfile) -> None:
    async with mcp_client(profile, dut_profile) as (client, _):
        result = await client.call_tool("relay_toggle", {"relay": 0})
    assert result.is_error is True
    assert json.loads(result.content[0].text)["error"]["code"] == "UNKNOWN_TOOL"


async def test_task_from_the_spec_over_mcp(profile: FixtureProfile, dut_profile: DutProfile) -> None:
    """Switch the relay on, read the answer over UART, compare with the expected one."""
    async with mcp_client(profile, dut_profile) as (client, dispatcher):
        await client.call_tool("relay_set", {"relay": 0, "state": "on"})
        boot = await client.call_tool("uart_read", {"port": 1, "until": "ready", "timeout_ms": 2000})
        await client.call_tool("uart_send", {"port": 1, "data": "PING"})
        reply = await client.call_tool("uart_read", {"port": 1, "until": "PONG"})
    assert boot.structured_content["matched"]
    assert reply.structured_content["matched"]
    calls = [r for r in dispatcher.journal.records if r["type"] == "call"]
    assert [c["tool"] for c in calls] == ["relay_set", "uart_read", "uart_send", "uart_read"]
    assert {c["source"] for c in calls} == {"mcp"}
