"""Rules that depend on the fixture profile (allowlists and limits).

The bridge runs these checks to give early, clear errors; the board runs the
same checks again, because protection must work whatever the caller does.
"""

from __future__ import annotations

from fixture_mcp import chip
from fixture_mcp.contract import ToolSpec
from fixture_mcp.contract import models as m
from fixture_mcp.errors import ErrorCode, FixtureError, Stage
from fixture_mcp.profile import FixtureProfile


def _not_allowed(message: str, stage: Stage, **details: object) -> FixtureError:
    return FixtureError(ErrorCode.NOT_ALLOWED, message, dict(details), stage=stage)


def check_call(profile: FixtureProfile, spec: ToolSpec, params: m.Params, stage: Stage) -> None:
    match params:
        case m.GpioSetParams(pin=pin):
            g = profile.gpio_pin(pin)
            if g is None or g.mode != "out":
                reason = chip.RESERVED_GPIO.get(pin, "not an output in the fixture profile")
                raise _not_allowed(
                    f"GPIO{pin} cannot be driven: {reason}",
                    stage,
                    pin=pin,
                    allowed=[o.pin for o in profile.outputs()],
                )
        case m.GpioReadParams(pin=pin):
            if profile.gpio_pin(pin) is None:
                reason = chip.RESERVED_GPIO.get(pin, "not declared in the fixture profile")
                raise _not_allowed(
                    f"GPIO{pin} cannot be read: {reason}", stage, pin=pin, allowed=[g.pin for g in profile.gpio]
                )
        case m.RelaySetParams(relay=relay):
            if profile.relay(relay) is None:
                raise _not_allowed(
                    f"relay {relay} is not declared", stage, relay=relay, allowed=[r.relay for r in profile.relays]
                )
        case m.UartSendParams(port=port) | m.UartReadParams(port=port):
            if profile.uart_port(port) is None:
                raise _not_allowed(
                    f"UART{port} is not declared", stage, port=port, allowed=[u.port for u in profile.uart]
                )
            if isinstance(params, m.UartSendParams):
                size = len(params.payload())
                if size > profile.limits.uart_max_write:
                    raise FixtureError(
                        ErrorCode.LIMIT_EXCEEDED,
                        f"payload is {size} bytes, limit is {profile.limits.uart_max_write}",
                        {"bytes": size, "limit": profile.limits.uart_max_write},
                        stage=stage,
                    )
        case m.AdcSampleParams(channel=channel):
            if profile.adc_channel(channel) is None:
                raise _not_allowed(
                    f"ADC channel {channel} is not declared",
                    stage,
                    channel=channel,
                    allowed=[a.channel for a in profile.adc],
                )
        case m.I2cScanParams(bus=bus):
            if profile.i2c_bus(bus) is None:
                raise _not_allowed(
                    f"I2C bus {bus} is not declared", stage, bus=bus, allowed=[b.bus for b in profile.i2c]
                )
        case m.CpuLoadParams(seconds=seconds):
            if seconds > profile.limits.cpu_load_max_s:
                raise FixtureError(
                    ErrorCode.LIMIT_EXCEEDED,
                    f"seconds={seconds} is above the limit {profile.limits.cpu_load_max_s}",
                    {"seconds": seconds, "limit": profile.limits.cpu_load_max_s},
                    stage=stage,
                )
        case _:
            pass
