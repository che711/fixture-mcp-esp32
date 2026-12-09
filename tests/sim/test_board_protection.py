"""The board protects itself: raw wire messages that bypass the bridge.

Each limit from the spec has a test here. The firmware must pass the same
checks; these tests describe what "protected" means.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from fixture_mcp.profile import FixtureProfile
from fixture_mcp.protocol import DEFAULT_PORT, decode, encode, request
from fixture_mcp.sim import DutProfile, SimBoard, SimTcpServer
from tests.conftest import new_board

pytestmark = pytest.mark.sim_only


class Raw:
    """Talks to a SimBoard with hand-written wire messages."""

    def __init__(self, board: SimBoard) -> None:
        self.board = board
        self.n = 0

    async def op(self, op: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        self.n += 1
        return await self.board.handle(decode(encode(request(self.n, op, args or {}))))

    async def call(self, tool: str, params: dict[str, Any], timeout_ms: int | None = None) -> dict[str, Any]:
        args: dict[str, Any] = {"tool": tool, "params": params}
        if timeout_ms is not None:
            args["timeout_ms"] = timeout_ms
        return await self.op("call", args)


def code(response: dict[str, Any]) -> str | None:
    return None if response["ok"] else response["error"]["code"]


@pytest.fixture
async def board(profile: FixtureProfile, dut_profile: DutProfile):
    b = new_board(profile, dut_profile)
    yield b
    await b.close()


@pytest.fixture
async def raw(board: SimBoard) -> Raw:
    r = Raw(board)
    assert (await r.op("session.begin", {"run_id": "t", "max_run_s": 60}))["ok"]
    return r


async def test_call_without_session_is_refused(board: SimBoard) -> None:
    assert code(await Raw(board).call("gpio_read", {"pin": 6})) == "NO_SESSION"


async def test_unknown_op_and_bad_version(board: SimBoard) -> None:
    r = Raw(board)
    assert code(await r.op("reboot")) == "PROTOCOL_ERROR"
    assert code(await board.handle({"v": 2, "id": 1, "op": "hello", "args": {}})) == "PROTOCOL_ERROR"


async def test_unknown_tool_is_refused(raw: Raw) -> None:
    assert code(await raw.call("flash_erase", {})) == "UNKNOWN_TOOL"
    assert code(await raw.call("relay_toggle", {"relay": 0})) == "UNKNOWN_TOOL"
    assert code(await raw.call("power_status", {})) == "UNKNOWN_TOOL"  # module off
    assert code(await raw.call("fixture_info", {})) == "UNKNOWN_TOOL"  # bridge-only


@pytest.mark.parametrize(
    "params",
    [{"pin": "5", "level": 1}, {"pin": 5, "level": 3}, {"pin": 5, "level": 1, "drive_ma": 40}, {}],
    ids=["string-pin", "level-3", "unknown-field", "empty"],
)
async def test_board_checks_the_schema_itself(raw: Raw, params: dict[str, Any]) -> None:
    response = await raw.call("gpio_set", params)
    assert code(response) == "INVALID_PARAMS"
    assert response["error"]["details"]["errors"]


@pytest.mark.parametrize("pin", [0, 6, 12, 17, 19, 43])
async def test_board_checks_the_pin_allowlist_itself(raw: Raw, board: SimBoard, pin: int) -> None:
    assert code(await raw.call("gpio_set", {"pin": pin, "level": 1})) == "NOT_ALLOWED"
    assert board.relays == {0: False, 1: False}  # GPIO12 is the relay pin: still off


async def test_board_checks_limits_itself(raw: Raw) -> None:
    assert code(await raw.call("uart_send", {"port": 1, "data": "x" * 300})) == "LIMIT_EXCEEDED"
    assert code(await raw.call("cpu_load", {"kind": "pi", "seconds": 31, "cores": [0]})) == "LIMIT_EXCEEDED"


async def test_board_own_timeout(raw: Raw) -> None:
    response = await raw.call("cpu_load", {"kind": "pi", "seconds": 1, "cores": [0]}, timeout_ms=10)
    assert code(response) == "TIMEOUT"
    assert response["error"]["details"] == {"timeout_ms": 10}


async def test_relay_guard_trips_on_a_shorted_rail(profile: FixtureProfile, dut_profile: DutProfile) -> None:
    board = new_board(profile, dut_profile, ["rail_short"])
    r = Raw(board)
    await r.op("session.begin", {"run_id": "t", "max_run_s": 60})
    response = await r.call("relay_set", {"relay": 0, "state": "on"})
    assert code(response) == "GUARD_TRIPPED"
    details = response["error"]["details"]
    assert details["mv"] < details["min_mv"] == 500
    assert board.relays[0] is False and board.dut is not None and not board.dut.powered
    await board.close()


async def test_session_end_rolls_everything_back(raw: Raw, board: SimBoard) -> None:
    await raw.call("gpio_set", {"pin": 5, "level": 1})
    await raw.call("relay_set", {"relay": 0, "state": "on"})
    await raw.call("relay_set", {"relay": 1, "state": "on"})
    await asyncio.sleep(0.05)
    await raw.call("gpio_set", {"pin": 4, "level": 0})  # the boot log is in the buffer by now
    assert board.uart_rx[1]
    assert (await raw.op("session.end"))["result"] == {"rolled_back": True}
    assert board.gpio_out == {4: 1, 5: 0}
    assert board.relays == {0: False, 1: False}
    assert board.uart_rx[1] == bytearray()
    assert board.events[-1] == ("rollback", "session_end")


async def test_run_time_limit_rolls_back_without_any_call(board: SimBoard) -> None:
    r = Raw(board)
    await r.op("session.begin", {"run_id": "short", "max_run_s": 0.15})
    await r.call("relay_set", {"relay": 0, "state": "on"})
    assert board.relays[0] is True
    await asyncio.sleep(0.3)
    assert board.relays[0] is False  # the watchdog acted on its own
    assert ("rollback", "run_timeout") in board.events
    assert code(await r.call("gpio_read", {"pin": 6})) == "RUN_EXPIRED"


async def test_run_limit_above_the_profile_is_refused(board: SimBoard) -> None:
    assert code(await Raw(board).op("session.begin", {"run_id": "t", "max_run_s": 3600})) == "LIMIT_EXCEEDED"


async def test_second_session_is_refused(raw: Raw) -> None:
    assert code(await raw.op("session.begin", {"run_id": "other", "max_run_s": 10})) == "BUSY"


# --- over TCP ------------------------------------------------------------------------


async def _open(server: SimTcpServer) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    return await asyncio.open_connection("127.0.0.1", server.port)


async def _ask(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, msg: dict[str, Any]) -> dict[str, Any]:
    writer.write(encode(msg))
    await writer.drain()
    return json.loads(await asyncio.wait_for(reader.readline(), 2))


@pytest.fixture
async def server(board: SimBoard):
    srv = await SimTcpServer(board, "127.0.0.1", 0).start()
    assert srv.port != DEFAULT_PORT
    yield srv
    await srv.stop()


async def test_dropped_link_rolls_back(server: SimTcpServer, board: SimBoard) -> None:
    reader, writer = await _open(server)
    await _ask(reader, writer, request(1, "session.begin", {"run_id": "t", "max_run_s": 60}))
    on = await _ask(reader, writer, request(2, "call", {"tool": "relay_set", "params": {"relay": 0, "state": "on"}}))
    assert on["ok"] and board.relays[0] is True
    writer.close()
    await asyncio.sleep(0.1)
    assert board.relays[0] is False
    assert board.events[-1] == ("rollback", "disconnect")


async def test_silent_link_rolls_back(server: SimTcpServer, board: SimBoard) -> None:
    board.idle_timeout_s = 0.1
    reader, writer = await _open(server)
    await _ask(reader, writer, request(1, "session.begin", {"run_id": "t", "max_run_s": 60}))
    await _ask(reader, writer, request(2, "call", {"tool": "relay_set", "params": {"relay": 1, "state": "on"}}))
    await asyncio.sleep(0.3)
    assert board.relays[1] is False
    assert ("rollback", "idle") in board.events
    assert await asyncio.wait_for(reader.readline(), 1) == b""  # board closed the link
    writer.close()


async def test_second_client_gets_busy(server: SimTcpServer) -> None:
    reader, writer = await _open(server)
    await _ask(reader, writer, request(1, "hello"))
    reader2, writer2 = await _open(server)
    busy = json.loads(await asyncio.wait_for(reader2.readline(), 2))
    assert busy["id"] is None and busy["error"]["code"] == "BUSY"
    writer.close()
    writer2.close()


async def test_garbage_line_keeps_the_link(server: SimTcpServer) -> None:
    reader, writer = await _open(server)
    writer.write(b"not json\n")
    await writer.drain()
    bad = json.loads(await asyncio.wait_for(reader.readline(), 2))
    assert bad["error"]["code"] == "PROTOCOL_ERROR"
    assert (await _ask(reader, writer, request(2, "ping")))["ok"]
    writer.close()
