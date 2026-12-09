"""The tool contract: which tools exist, their schemas, timeouts and behaviour."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import ValidationError

from fixture_mcp.contract import models as m
from fixture_mcp.errors import ErrorCode, FixtureError, Stage

ToolKind = Literal["read", "set", "action"]

KIND_MEANING: dict[str, str] = {
    "read": "does not change the fixture; safe to repeat",
    "set": "changes the fixture; idempotent - repeating the call leaves the same state",
    "action": "has a side effect: bytes sent, buffer consumed or CPU loaded; not idempotent",
}


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    params: type[m.Params]
    result: type[m.Result]
    kind: ToolKind
    timeout_base_ms: int
    timeout_param: str | None = None  # timeout grows with this parameter
    timeout_factor: int = 1
    module: str | None = None  # None = core set
    local: bool = False  # answered by the bridge without asking the board
    policy: str = ""  # extra rule checked against the fixture profile

    @property
    def idempotent(self) -> bool:
        return self.kind in ("read", "set")

    def timeout_ms(self, params: m.Params) -> int:
        extra = int(getattr(params, self.timeout_param)) * self.timeout_factor if self.timeout_param else 0
        return self.timeout_base_ms + extra

    def timeout_text(self) -> str:
        if not self.timeout_param:
            return f"{self.timeout_base_ms} ms"
        factor = f" x {self.timeout_factor}" if self.timeout_factor != 1 else ""
        return f"{self.timeout_param}{factor} + {self.timeout_base_ms} ms"

    def input_schema(self) -> dict[str, Any]:
        return self.params.model_json_schema()

    def output_schema(self) -> dict[str, Any]:
        return self.result.model_json_schema()


TOOLS: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in [
        ToolSpec(
            name="fixture_info",
            description=(
                "Describe the fixture: GPIO pins with names and modes, relays, UART ports, ADC channels, "
                "I2C buses, limits and enabled modules. Call it first to learn what is allowed."
            ),
            params=m.FixtureInfoParams,
            result=m.FixtureInfoResult,
            kind="read",
            timeout_base_ms=200,
            local=True,
        ),
        ToolSpec(
            name="gpio_set",
            description=(
                "Drive a fixture GPIO output to 0 or 1. Only pins with mode 'out' from fixture_info are allowed. "
                "Idempotent: setting the same level again changes nothing."
            ),
            params=m.GpioSetParams,
            result=m.GpioSetResult,
            kind="set",
            timeout_base_ms=200,
            policy="`pin` must be a GPIO with mode `out` in the profile.",
        ),
        ToolSpec(
            name="gpio_read",
            description="Read the level of a fixture GPIO listed in fixture_info. Output pins return their driven level.",
            params=m.GpioReadParams,
            result=m.GpioReadResult,
            kind="read",
            timeout_base_ms=200,
            policy="`pin` must be a GPIO declared in the profile (mode `in` or `out`).",
        ),
        ToolSpec(
            name="relay_set",
            description=(
                "Switch a relay on or off; relays power the device under test. Idempotent. If the relay has a "
                "guard, the board measures the guarded voltage right after switching on and switches the relay "
                "off again with GUARD_TRIPPED when the value is outside the safe window."
            ),
            params=m.RelaySetParams,
            result=m.RelaySetResult,
            kind="set",
            timeout_base_ms=1000,
            policy="`relay` must be declared in the profile.",
        ),
        ToolSpec(
            name="uart_send",
            description="Send text (or hex bytes) to a UART port of the device under test. Appends '\\n' by default.",
            params=m.UartSendParams,
            result=m.UartSendResult,
            kind="action",
            timeout_base_ms=500,
            policy="`port` must be declared in the profile; payload bytes (with newline) <= `limits.uart_max_write`.",
        ),
        ToolSpec(
            name="uart_read",
            description=(
                "Read what the device sent on a UART port since the last read. Returns when `until` arrives, "
                "`max_bytes` are collected or `timeout_ms` passes. The board buffers UART input all the time, "
                "so boot logs are not lost between calls."
            ),
            params=m.UartReadParams,
            result=m.UartReadResult,
            kind="action",
            timeout_base_ms=500,
            timeout_param="timeout_ms",
            policy="`port` must be declared in the profile.",
        ),
        ToolSpec(
            name="adc_sample",
            description=(
                "Measure voltage on an ADC channel in millivolts. The divider from the profile is applied, so the "
                "value is the voltage at the measured point. Averages `samples` readings."
            ),
            params=m.AdcSampleParams,
            result=m.AdcSampleResult,
            kind="read",
            timeout_base_ms=500,
            policy="`channel` must be declared in the profile.",
        ),
        ToolSpec(
            name="i2c_scan",
            description="Scan an I2C bus (addresses 0x08-0x77) and return the addresses that answered.",
            params=m.I2cScanParams,
            result=m.I2cScanResult,
            kind="read",
            timeout_base_ms=1000,
            policy="`bus` must be declared in the profile.",
        ),
        ToolSpec(
            name="power_status",
            description="Battery voltage, charge percent, minutes left and charger state.",
            params=m.PowerStatusParams,
            result=m.PowerStatusResult,
            kind="read",
            timeout_base_ms=500,
            module="power",
        ),
        ToolSpec(
            name="cpu_load",
            description=(
                "Run a compute job with a known answer on the fixture's own CPU cores for `seconds` and check "
                "every result. Gives a repeatable CPU load and a self-test of the board under load."
            ),
            params=m.CpuLoadParams,
            result=m.CpuLoadResult,
            kind="action",
            timeout_base_ms=3000,
            timeout_param="seconds",
            timeout_factor=1000,
            module="load",
            policy="`seconds` <= `limits.cpu_load_max_s`.",
        ),
    ]
}

MODULES: tuple[str, ...] = ("power", "load")


def available_tools(modules: Iterable[str]) -> dict[str, ToolSpec]:
    enabled = set(modules)
    return {name: spec for name, spec in TOOLS.items() if spec.module is None or spec.module in enabled}


def get_tool(name: str, modules: Iterable[str], stage: Stage) -> ToolSpec:
    tools = available_tools(modules)
    if name not in tools:
        raise FixtureError(
            ErrorCode.UNKNOWN_TOOL,
            f"tool '{name}' is not available",
            {"available": sorted(tools)},
            stage=stage,
        )
    return tools[name]


def parse_params(spec: ToolSpec, raw: Mapping[str, Any] | None, stage: Stage) -> m.Params:
    if raw is None:
        raw = {}
    if not isinstance(raw, Mapping):
        raise FixtureError(ErrorCode.INVALID_PARAMS, "params must be an object", stage=stage)
    try:
        return spec.params.model_validate(dict(raw))
    except ValidationError as exc:
        problems = [
            {"field": ".".join(str(p) for p in err["loc"]) or "(params)", "problem": err["msg"]}
            for err in exc.errors()
        ]
        raise FixtureError(
            ErrorCode.INVALID_PARAMS,
            f"invalid params for {spec.name}: " + "; ".join(f"{p['field']}: {p['problem']}" for p in problems),
            {"errors": problems},
            stage=stage,
        ) from None
