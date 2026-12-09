"""Injected faults: what the agent observes when the device or the board misbehaves."""

from __future__ import annotations

import asyncio

import pytest

from fixture_mcp.errors import ErrorCode, FixtureError
from fixture_mcp.sim import parse_faults
from tests.conftest import MakeFixture, ask

pytestmark = pytest.mark.sim_only


async def test_no_boot_device_stops_after_rom(make_fixture: MakeFixture) -> None:
    fx = await make_fixture(faults=["no_boot"])
    await fx.call("relay_set", {"relay": 0, "state": "on"})
    log = await fx.call("uart_read", {"port": 1, "until": "ready", "timeout_ms": 300})
    assert log["timed_out"] and log["data"].strip() == "ESP-ROM:esp32s3-20210327"
    assert (await fx.call("gpio_read", {"pin": 6}))["level"] == 0
    assert (await ask(fx, "PING", "PONG", timeout_ms=100))["timed_out"]
    assert 3250 <= (await fx.call("adc_sample", {"channel": 0}))["mv"] <= 3350  # power is fine


async def test_brownout_shows_on_adc_and_in_the_log(make_fixture: MakeFixture) -> None:
    fx = await make_fixture(faults=["brownout"])
    on = await fx.call("relay_set", {"relay": 0, "state": "on"})
    assert on["guard_mv"] < 2800  # low, but inside the guard window: not a short
    log = await fx.call("uart_read", {"port": 1, "max_bytes": 4096, "timeout_ms": 100})
    assert log["data"].count("Brownout detector was triggered") >= 2 and "ready" not in log["data"]
    assert (await fx.call("gpio_read", {"pin": 6}))["level"] == 0


async def test_rail_short_trips_the_guard(make_fixture: MakeFixture) -> None:
    fx = await make_fixture(faults=["rail_short"])
    with pytest.raises(FixtureError) as err:
        await fx.call("relay_set", {"relay": 0, "state": "on"})
    assert err.value.code == ErrorCode.GUARD_TRIPPED and err.value.stage == "board"
    assert fx.sim.relays[0] is False
    assert (await fx.call("adc_sample", {"channel": 0}))["mv"] < 50  # relay is off again


async def test_missing_i2c_device(make_fixture: MakeFixture) -> None:
    fx = await make_fixture(faults=["i2c_missing"])
    await fx.call("relay_set", {"relay": 0, "state": "on"})
    log = await fx.call("uart_read", {"port": 1, "until": "ready", "timeout_ms": 2000})
    assert "0x48 not responding" in log["data"] and "sensor at 0x48 ok" not in log["data"]
    assert (await fx.call("i2c_scan", {}))["addresses"] == [0x50]


async def test_uart_noise_hides_the_answers(make_fixture: MakeFixture) -> None:
    fx = await make_fixture(faults=["uart_noise"])
    await fx.call("relay_set", {"relay": 0, "state": "on"})
    log = await fx.call("uart_read", {"port": 1, "until": "ready", "timeout_ms": 300})
    assert log["timed_out"] and log["bytes"] > 50 and "ready" not in log["data"]
    assert (await fx.call("gpio_read", {"pin": 6}))["level"] == 1  # the device itself is running


async def test_wrong_compute_answer_is_caught_twice(make_fixture: MakeFixture) -> None:
    fx = await make_fixture(faults=["compute_error"])
    result = await fx.call("cpu_load", {"kind": "matmul", "seconds": 1, "cores": [0, 1]})
    assert result["answer_ok"] is False and result["errors"] >= 1  # board's own check
    assert result["reference_match"] is False  # bridge's check against the PC reference


async def test_board_hang_drops_the_run(make_fixture: MakeFixture) -> None:
    fx = await make_fixture(faults=["hang:i2c_scan"])
    await fx.call("relay_set", {"relay": 0, "state": "on"})
    with pytest.raises(FixtureError) as err:
        await fx.call("i2c_scan", {})
    assert err.value.code == ErrorCode.TIMEOUT and err.value.stage == "bridge"
    with pytest.raises(FixtureError) as after:
        await fx.call("gpio_read", {"pin": 6})
    assert after.value.code == ErrorCode.BOARD_UNREACHABLE
    await asyncio.sleep(0.05)
    assert fx.sim.relays[0] is False  # the board rolled back when the link went down
    assert fx.journal.records[-1]["type"] == "call"
    assert any(r.get("name") == "link_dropped" for r in fx.journal.records)


def test_unknown_fault_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown fault"):
        parse_faults(["overheat"])
    assert parse_faults(["hang:uart_read", "no_boot"]).names() == ["no_boot", "hang:uart_read"]
