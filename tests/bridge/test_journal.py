"""The run journal: every call, accepted or refused, with enough data to replay it."""

from __future__ import annotations

import pytest

from fixture_mcp.bridge import Dispatcher, Journal
from fixture_mcp.errors import FixtureError
from tests.conftest import MakeFixture


async def test_journal_records_the_whole_run(make_fixture: MakeFixture) -> None:
    fx = await make_fixture()
    await fx.call("relay_set", {"relay": 0, "state": "on"})
    await fx.call("uart_read", {"port": 1, "until": "ready", "timeout_ms": 2000})
    with pytest.raises(FixtureError):
        await fx.call("gpio_set", {"pin": 0, "level": 1})
    with pytest.raises(FixtureError):
        await fx.call("gpio_set", {"pin": "4", "level": 1})
    await fx.stop()

    path = fx.journal.path
    assert path is not None
    records = Journal.read(path)
    assert records == fx.journal.records  # file and memory agree
    start, *calls, end = [r for r in records if r["type"] != "event"]

    assert start["type"] == "run_start"
    assert start["run_id"] == fx.run_id and start["profile_hash"] == fx.profile.hash
    assert start["backend"] in ("sim",) or start["backend"].startswith("tcp://")
    assert [c["seq"] for c in calls] == [1, 2, 3, 4]
    assert [c["tool"] for c in calls] == ["relay_set", "uart_read", "gpio_set", "gpio_set"]
    assert [c["ok"] for c in calls] == [True, True, False, False]

    # defaults are filled in, so a replay sends exactly the same call
    assert calls[1]["params"] == {
        "port": 1, "max_bytes": 1024, "timeout_ms": 2000, "until": "ready", "encoding": "utf8"
    }
    assert calls[1]["result"]["matched"] is True
    # a refused call keeps what the caller sent and who refused it
    assert calls[2]["error"]["code"] == "NOT_ALLOWED" and calls[2]["error"]["stage"] == "bridge"
    assert calls[3]["params"] == {"pin": "4", "level": 1}
    assert calls[3]["error"]["code"] == "INVALID_PARAMS"

    assert end["type"] == "run_end" and end["calls"] == 4 and end["failed"] == 2
    assert any(r["type"] == "event" and r["name"] == "session_end" for r in records)
    assert all(r["ts"].endswith("Z") for r in records)


async def test_board_errors_are_journaled_with_board_stage(make_fixture: MakeFixture) -> None:
    fx = await make_fixture(faults=["rail_short"])
    with pytest.raises(FixtureError):
        await fx.call("relay_set", {"relay": 0, "state": "on"})
    last = fx.journal.records[-1]
    assert last["error"]["code"] == "GUARD_TRIPPED" and last["error"]["stage"] == "board"
    assert last["error"]["details"]["max_mv"] == 3600


async def test_same_seed_same_results(make_fixture: MakeFixture) -> None:
    """Determinism: two runs with the same calls give the same journal results."""

    async def run() -> list[dict]:
        fx: Dispatcher = await make_fixture()
        await fx.call("relay_set", {"relay": 0, "state": "on"})
        for _ in range(3):
            await fx.call("adc_sample", {"channel": 0, "samples": 4})
        await fx.call("i2c_scan", {})
        return [r["result"] for r in fx.journal.records if r["type"] == "call"]

    first, second = await run(), await run()
    assert first == second
