"""uart_send, uart_read, adc_sample, i2c_scan, fixture_info on every backend."""

from __future__ import annotations

import pytest

from fixture_mcp.bridge import Dispatcher
from fixture_mcp.errors import ErrorCode, FixtureError
from tests.conftest import ask, power_on_and_boot


async def test_device_answers_commands(fx: Dispatcher) -> None:
    await power_on_and_boot(fx)
    assert (await ask(fx, "PING", "PONG"))["matched"]
    reply = await ask(fx, "VERSION", "v1.0.0")
    assert reply["data"].strip() == "virtual-dut v1.0.0"
    assert (await ask(fx, "FORMAT C:", "ERR"))["matched"]


async def test_uart_read_reports_a_missing_answer(fx: Dispatcher) -> None:
    await power_on_and_boot(fx)
    result = await fx.call("uart_read", {"port": 1, "until": "NEVER", "timeout_ms": 100})
    assert result["timed_out"] is True and result["matched"] is False


async def test_device_without_power_does_not_listen(fx: Dispatcher) -> None:
    result = await ask(fx, "PING", "PONG", timeout_ms=150)
    assert result == {"port": 1, "data": "", "bytes": 0, "matched": False, "timed_out": True}


async def test_uart_read_leaves_the_rest_in_the_buffer(fx: Dispatcher) -> None:
    await fx.call("relay_set", {"relay": 0, "state": "on"})
    first = await fx.call("uart_read", {"port": 1, "until": "virtual-dut", "timeout_ms": 2000})
    assert first["data"].endswith("virtual-dut")
    rest = await fx.call("uart_read", {"port": 1, "until": "ready", "timeout_ms": 500})
    assert rest["data"].startswith(" v1.0.0")


async def test_uart_read_max_bytes(fx: Dispatcher) -> None:
    await fx.call("relay_set", {"relay": 0, "state": "on"})
    result = await fx.call("uart_read", {"port": 1, "max_bytes": 7, "timeout_ms": 2000})
    assert result["data"] == "ESP-ROM" and result["bytes"] == 7


async def test_uart_hex_in_and_out(fx: Dispatcher) -> None:
    await power_on_and_boot(fx)
    await fx.call("uart_send", {"port": 1, "data": "50494e47", "encoding": "hex"})  # "PING"
    result = await fx.call("uart_read", {"port": 1, "until": "PONG", "encoding": "hex"})
    assert bytes.fromhex(result["data"]).endswith(b"PONG")


async def test_uart_send_respects_the_write_limit(fx: Dispatcher) -> None:
    with pytest.raises(FixtureError) as err:
        await fx.call("uart_send", {"port": 1, "data": "x" * 256})  # 256 + newline > 256
    assert err.value.code == ErrorCode.LIMIT_EXCEEDED
    assert err.value.details == {"bytes": 257, "limit": 256}


async def test_uart_port_must_be_declared(fx: Dispatcher) -> None:
    with pytest.raises(FixtureError) as err:
        await fx.call("uart_read", {"port": 2})
    assert err.value.code == ErrorCode.NOT_ALLOWED


async def test_adc_sees_the_device_rail(fx: Dispatcher) -> None:
    off = await fx.call("adc_sample", {"channel": 0})
    await fx.call("relay_set", {"relay": 0, "state": "on"})
    on = await fx.call("adc_sample", {"channel": 0, "samples": 32})
    assert off["mv"] < 50
    assert on["name"] == "dut_rail" and on["samples"] == 32
    assert 3250 <= on["mv"] <= 3350
    assert on["min_mv"] <= on["mv"] <= on["max_mv"]


async def test_adc_channel_must_be_declared(fx: Dispatcher) -> None:
    with pytest.raises(FixtureError) as err:
        await fx.call("adc_sample", {"channel": 3})
    assert err.value.code == ErrorCode.NOT_ALLOWED


async def test_i2c_scan_finds_the_device_only_when_powered(fx: Dispatcher) -> None:
    assert (await fx.call("i2c_scan", {}))["addresses"] == []
    await fx.call("relay_set", {"relay": 0, "state": "on"})
    found = await fx.call("i2c_scan", {"bus": 0})
    assert found == {"bus": 0, "addresses": [0x48, 0x50], "addresses_hex": ["0x48", "0x50"]}


async def test_i2c_bus_must_be_declared(fx: Dispatcher) -> None:
    with pytest.raises(FixtureError) as err:
        await fx.call("i2c_scan", {"bus": 1})
    assert err.value.code == ErrorCode.NOT_ALLOWED


async def test_fixture_info_describes_the_wiring(fx: Dispatcher) -> None:
    info = await fx.call("fixture_info", {})
    assert info["run_id"] == fx.run_id
    assert info["profile_hash"] == fx.profile.hash
    assert "cpu_load" in info["tools"] and "power_status" not in info["tools"]
    assert {r["name"] for r in info["relays"]} == {"dut_power", "aux_power"}
    assert info["relays"][0]["guard"] == "adc 0 within 500..3600 mV after 30 ms"
    assert [g["pin"] for g in info["gpio"] if g["mode"] == "out"] == [4, 5]
    assert info["limits"]["uart_max_write"] == 256
