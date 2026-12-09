"""Parameter and result models of every MCP tool.

These models are the single source of the contract: JSON Schema files in
`contract/schemas/` and the reference tables in `contract/CONTRACT.md` are
generated from them (`fixture contract export`).
"""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

_HEX = re.compile(r"^(?:[0-9a-fA-F]{2})+$")


class Params(BaseModel):
    """Tool input. Strict: no type coercion ("4" is not 4), no unknown fields."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Result(BaseModel):
    """Tool output."""

    model_config = ConfigDict(extra="forbid")


def _not_bool(value: object) -> object:
    # true == 1 in Python; for pins, levels and ports a JSON true/false is a caller mistake
    if isinstance(value, bool):
        raise ValueError("true/false is not a number")
    return value


NotBool = BeforeValidator(_not_bool)

Pin = Annotated[int, Field(ge=0, le=48, description="GPIO number of the fixture board.")]
Level = Annotated[Literal[0, 1], NotBool, Field(description="Logic level: 0 = low, 1 = high.")]
UartPortNo = Annotated[
    Literal[1, 2], NotBool, Field(description="UART port of the fixture (UART0 is the console).")
]
Encoding = Literal["utf8", "hex"]
Kind = Literal["pi", "sieve", "matmul", "sha256", "fft"]


# --- fixture_info -----------------------------------------------------------


class FixtureInfoParams(Params):
    pass


class InfoGpio(Result):
    pin: int
    name: str
    mode: Literal["in", "out"]
    default: Literal[0, 1] | None = Field(description="Level after rollback (outputs only).")


class InfoRelay(Result):
    relay: int
    name: str
    guard: str | None = Field(description="Safe window checked after switching on, if any.")


class InfoUart(Result):
    port: int
    name: str
    baud: int


class InfoAdc(Result):
    channel: int
    name: str
    gpio: int
    divider: float


class InfoI2c(Result):
    bus: int
    name: str
    freq_hz: int


class FixtureInfoResult(Result):
    fixture: str = Field(description="Fixture profile name.")
    board: str
    firmware: str = Field(description="Firmware (or simulator) version reported by the board.")
    protocol: int
    profile_hash: str
    run_id: str
    tools: list[str] = Field(description="Tools available in this run.")
    modules: list[str]
    gpio: list[InfoGpio]
    relays: list[InfoRelay]
    uart: list[InfoUart]
    adc: list[InfoAdc]
    i2c: list[InfoI2c]
    limits: dict[str, int | float]


# --- gpio -------------------------------------------------------------------


class GpioSetParams(Params):
    pin: Pin
    level: Level


class GpioSetResult(Result):
    pin: int
    level: Literal[0, 1] = Field(description="Level read back after setting.")
    changed: bool = Field(description="False when the pin already had this level.")


class GpioReadParams(Params):
    pin: Pin


class GpioReadResult(Result):
    pin: int
    level: Literal[0, 1]


# --- relay ------------------------------------------------------------------


class RelaySetParams(Params):
    relay: int = Field(ge=0, le=7, description="Relay number from the fixture profile.")
    state: Literal["on", "off"]


class RelaySetResult(Result):
    relay: int
    state: Literal["on", "off"]
    changed: bool = Field(description="False when the relay already was in this state.")
    guard_mv: int | None = Field(
        default=None, description="Guarded voltage measured right after switching on (mV), if the relay has a guard."
    )


# --- uart -------------------------------------------------------------------


class UartSendParams(Params):
    port: UartPortNo
    data: str = Field(min_length=1, max_length=512, description="Text, or hex bytes like '0a1bff' when encoding='hex'.")
    encoding: Encoding = Field(default="utf8", description="How `data` is written.")
    newline: bool = Field(default=True, description="Append '\\n' after the data.")

    @model_validator(mode="after")
    def _hex_is_valid(self) -> UartSendParams:
        if self.encoding == "hex" and not _HEX.match(self.data):
            raise ValueError("data must be an even number of hex digits when encoding='hex'")
        return self

    def payload(self) -> bytes:
        raw = bytes.fromhex(self.data) if self.encoding == "hex" else self.data.encode("utf-8")
        return raw + (b"\n" if self.newline else b"")


class UartSendResult(Result):
    port: int
    bytes_sent: int


class UartReadParams(Params):
    port: UartPortNo
    max_bytes: int = Field(default=1024, ge=1, le=4096, description="Return at most this many bytes.")
    timeout_ms: int = Field(
        default=500, ge=0, le=10_000, description="How long to wait for data. 0 = return what is already buffered."
    )
    until: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        description="Return as soon as this text arrives (it is included in `data`; the rest stays buffered).",
    )
    encoding: Encoding = Field(default="utf8", description="How `data` is returned.")


class UartReadResult(Result):
    port: int
    data: str
    bytes: int = Field(description="Number of bytes taken from the buffer.")
    matched: bool = Field(description="True when `until` was found.")
    timed_out: bool = Field(description="True when `until` was given and did not arrive in time.")


# --- adc --------------------------------------------------------------------


class AdcSampleParams(Params):
    channel: int = Field(ge=0, le=7, description="ADC channel number from the fixture profile.")
    samples: int = Field(default=8, ge=1, le=64, description="How many readings to average.")


class AdcSampleResult(Result):
    channel: int
    name: str
    mv: int = Field(description="Average voltage at the measured point, divider applied (mV).")
    min_mv: int
    max_mv: int
    samples: int


# --- i2c --------------------------------------------------------------------


class I2cScanParams(Params):
    bus: Annotated[Literal[0, 1], NotBool] = Field(default=0, description="I2C bus from the fixture profile.")


class I2cScanResult(Result):
    bus: int
    addresses: list[int] = Field(description="7-bit addresses that acknowledged, ascending.")
    addresses_hex: list[str]


# --- power module -----------------------------------------------------------


class PowerStatusParams(Params):
    pass


class PowerStatusResult(Result):
    battery_mv: int
    percent: int = Field(ge=0, le=100)
    minutes_left: int | None = Field(description="Forecast to the deep-sleep threshold; null when unknown.")
    charging: Literal["off", "charging", "full"]
    charger_enabled: bool
    temp_c: float | None


# --- load module ------------------------------------------------------------


class CpuLoadParams(Params):
    kind: Kind = Field(description="Compute job; each has a known correct answer (see CONTRACT.md).")
    seconds: int = Field(ge=1, le=60, description="How long to keep the cores busy.")
    cores: list[Annotated[Literal[0, 1], NotBool]] = Field(
        min_length=1, max_length=2, json_schema_extra={"uniqueItems": True}, description="CPU cores to load."
    )
    cpu_mhz: Annotated[Literal[80, 160, 240], NotBool] = Field(default=240, description="CPU clock during the job.")
    precision: Literal["float", "double"] = Field(
        default="float", description="Number type for pi/matmul/fft. double runs in software and is slower."
    )

    @field_validator("cores")
    @classmethod
    def _unique(cls, cores: list[int]) -> list[int]:
        if len(set(cores)) != len(cores):
            raise ValueError("cores must not repeat")
        return sorted(cores)


class CpuLoadResult(Result):
    kind: Kind
    seconds: int
    cores: list[int]
    cpu_mhz: int
    precision: Literal["float", "double"]
    iterations: int = Field(description="Jobs completed on all cores.")
    iterations_per_core: list[int]
    elapsed_ms: int
    answer: str = Field(description="Answer of the last completed job.")
    answer_ok: bool = Field(description="Board's own check of every job against the known answer.")
    errors: int = Field(description="Jobs whose answer was wrong.")
    reference_match: bool | None = Field(
        default=None, description="Bridge's independent check of `answer` against the reference on the PC."
    )
