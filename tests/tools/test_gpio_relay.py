"""gpio_set, gpio_read, relay_set through the bridge, on every backend."""

from __future__ import annotations

import pytest

from fixture_mcp.bridge import Dispatcher
from fixture_mcp.errors import ErrorCode, FixtureError
from tests.conftest import power_on_and_boot


async def test_gpio_set_reads_back(fx: Dispatcher) -> None:
    result = await fx.call("gpio_set", {"pin": 5, "level": 1})
    assert result == {"pin": 5, "level": 1, "changed": True}
    assert (await fx.call("gpio_read", {"pin": 5}))["level"] == 1


async def test_gpio_set_is_idempotent(fx: Dispatcher) -> None:
    first = await fx.call("gpio_set", {"pin": 5, "level": 1})
    second = await fx.call("gpio_set", {"pin": 5, "level": 1})
    assert first["changed"] is True
    assert second == {"pin": 5, "level": 1, "changed": False}


async def test_input_pins_follow_their_pull(fx: Dispatcher) -> None:
    assert (await fx.call("gpio_read", {"pin": 7}))["level"] == 1  # pull-up, nothing connected
    assert (await fx.call("gpio_read", {"pin": 6}))["level"] == 0  # device off, pull-down


@pytest.mark.parametrize(
    ("pin", "why"),
    [(6, "not an output"), (12, "not an output"), (0, "strapping"), (19, "USB D-"), (43, "console")],
    ids=["input-pin", "relay-pin", "strapping", "usb", "console"],
)
async def test_gpio_set_refuses_pins_outside_the_allowlist(fx: Dispatcher, pin: int, why: str) -> None:
    with pytest.raises(FixtureError) as err:
        await fx.call("gpio_set", {"pin": pin, "level": 1})
    assert err.value.code == ErrorCode.NOT_ALLOWED
    assert why in err.value.message
    assert err.value.details["allowed"] == [4, 5]


async def test_gpio_read_refuses_undeclared_pin(fx: Dispatcher) -> None:
    with pytest.raises(FixtureError) as err:
        await fx.call("gpio_read", {"pin": 21})
    assert err.value.code == ErrorCode.NOT_ALLOWED


async def test_relay_powers_the_device(fx: Dispatcher) -> None:
    on = await fx.call("relay_set", {"relay": 0, "state": "on"})
    assert on["changed"] is True
    assert 3200 <= on["guard_mv"] <= 3400
    log = (await fx.call("uart_read", {"port": 1, "until": "ready", "timeout_ms": 2000}))["data"]
    assert "virtual-dut v1.0.0" in log
    assert (await fx.call("gpio_read", {"pin": 6}))["level"] == 1


async def test_relay_set_is_idempotent(fx: Dispatcher) -> None:
    await power_on_and_boot(fx)
    again = await fx.call("relay_set", {"relay": 0, "state": "on"})
    assert again["changed"] is False
    assert (await fx.call("gpio_read", {"pin": 6}))["level"] == 1  # the device was not power-cycled
    assert "ESP-ROM" not in (await fx.call("uart_read", {"port": 1, "timeout_ms": 100}))["data"]  # no reboot


async def test_relay_off_removes_power(fx: Dispatcher) -> None:
    await power_on_and_boot(fx)
    off = await fx.call("relay_set", {"relay": 0, "state": "off"})
    assert off == {"relay": 0, "state": "off", "changed": True, "guard_mv": None}
    assert (await fx.call("gpio_read", {"pin": 6}))["level"] == 0
    assert (await fx.call("adc_sample", {"channel": 0}))["mv"] < 50


async def test_reset_line_reboots_the_device(fx: Dispatcher) -> None:
    await power_on_and_boot(fx)
    await fx.call("gpio_set", {"pin": 4, "level": 0})  # hold in reset
    assert (await fx.call("gpio_read", {"pin": 6}))["level"] == 0
    await fx.call("gpio_set", {"pin": 4, "level": 1})  # release
    log = await fx.call("uart_read", {"port": 1, "until": "ready", "timeout_ms": 2000})
    assert log["matched"] and "ESP-ROM" in log["data"]


async def test_unguarded_relay_switches_without_measuring(fx: Dispatcher) -> None:
    result = await fx.call("relay_set", {"relay": 1, "state": "on"})
    assert result["guard_mv"] is None


async def test_undeclared_relay_is_refused(fx: Dispatcher) -> None:
    with pytest.raises(FixtureError) as err:
        await fx.call("relay_set", {"relay": 3, "state": "on"})
    assert err.value.code == ErrorCode.NOT_ALLOWED
    assert err.value.details["allowed"] == [0, 1]
