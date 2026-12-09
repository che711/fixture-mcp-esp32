"""Fixture profile: what is wired to the board and which limits apply.

The same YAML file is used by the bridge, the simulator and (via a generated
header) the firmware. The board reports a hash of it in `hello`, so a bridge
and a board built for different wiring refuse to work together.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from fixture_mcp import chip
from fixture_mcp.contract import MODULES


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class GpioPin(_Strict):
    pin: int
    name: str
    mode: Literal["in", "out"]
    default: Literal[0, 1] = Field(default=0, description="Output level after rollback.")
    pull: Literal["none", "up", "down"] = "none"
    drive_ma: Literal[5, 10, 20, 40] = 10


class RelayGuard(_Strict):
    adc: int = Field(description="ADC channel that is checked after switching on.")
    min_mv: int
    max_mv: int
    settle_ms: int = Field(default=30, ge=0, le=500)

    def text(self) -> str:
        return f"adc {self.adc} within {self.min_mv}..{self.max_mv} mV after {self.settle_ms} ms"


class Relay(_Strict):
    relay: int = Field(ge=0, le=7)
    name: str
    gpio: int
    active_high: bool = True
    guard: RelayGuard | None = None


class UartPort(_Strict):
    port: Literal[1, 2]
    name: str
    tx: int
    rx: int
    baud: int = 115200


class AdcChannel(_Strict):
    channel: int = Field(ge=0, le=7)
    name: str
    gpio: int
    divider: float = Field(default=1.0, ge=1.0, description="Measured voltage = pin voltage x divider.")


class I2cBus(_Strict):
    bus: Literal[0, 1]
    name: str
    sda: int
    scl: int
    freq_hz: int = Field(default=100_000, ge=10_000, le=1_000_000)


class Limits(_Strict):
    max_run_s: float = Field(default=600, gt=0, description="Run time limit; the board rolls back when it passes.")
    idle_timeout_s: float = Field(default=10, gt=0, description="Silence on the link after which the board rolls back.")
    uart_max_write: int = Field(default=256, ge=1, le=512)
    max_drive_ma: Literal[5, 10, 20, 40] = 20
    cpu_load_max_s: int = Field(default=30, ge=1, le=60)


class FixtureProfile(_Strict):
    name: str
    board: str
    gpio: list[GpioPin] = []
    relays: list[Relay] = []
    uart: list[UartPort] = []
    adc: list[AdcChannel] = []
    i2c: list[I2cBus] = []
    limits: Limits = Limits()
    modules: list[str] = []

    @model_validator(mode="after")
    def _check(self) -> FixtureProfile:
        used: dict[int, str] = {}

        def claim(pin: int, owner: str) -> None:
            if pin not in chip.VALID_GPIO:
                raise ValueError(f"{owner}: GPIO{pin} does not exist on ESP32-S3")
            if pin in chip.RESERVED_GPIO:
                raise ValueError(f"{owner}: GPIO{pin} is reserved ({chip.RESERVED_GPIO[pin]})")
            if pin in used:
                raise ValueError(f"{owner}: GPIO{pin} is already used by {used[pin]}")
            used[pin] = owner

        for g in self.gpio:
            claim(g.pin, f"gpio '{g.name}'")
            if g.mode == "out" and g.drive_ma > self.limits.max_drive_ma:
                raise ValueError(f"gpio '{g.name}': drive_ma {g.drive_ma} > limits.max_drive_ma")
        for r in self.relays:
            claim(r.gpio, f"relay '{r.name}'")
        for u in self.uart:
            claim(u.tx, f"uart '{u.name}' tx")
            claim(u.rx, f"uart '{u.name}' rx")
        for a in self.adc:
            claim(a.gpio, f"adc '{a.name}'")
            if a.gpio not in chip.ADC1_GPIO:
                raise ValueError(f"adc '{a.name}': GPIO{a.gpio} is not ADC1 (only GPIO1..10 work with Wi-Fi on)")
        for b in self.i2c:
            claim(b.sda, f"i2c '{b.name}' sda")
            claim(b.scl, f"i2c '{b.name}' scl")

        for label, ids in (
            ("relay", [r.relay for r in self.relays]),
            ("uart port", [u.port for u in self.uart]),
            ("adc channel", [a.channel for a in self.adc]),
            ("i2c bus", [b.bus for b in self.i2c]),
        ):
            if len(ids) != len(set(ids)):
                raise ValueError(f"duplicate {label} number")
        names = [x.name for x in [*self.gpio, *self.relays, *self.uart, *self.adc, *self.i2c]]
        if len(names) != len(set(names)):
            raise ValueError("names must be unique across the profile")

        channels = {a.channel for a in self.adc}
        for r in self.relays:
            if r.guard and r.guard.adc not in channels:
                raise ValueError(f"relay '{r.name}': guard uses adc channel {r.guard.adc} that is not declared")
            if r.guard and r.guard.min_mv >= r.guard.max_mv:
                raise ValueError(f"relay '{r.name}': guard min_mv must be below max_mv")
        unknown = set(self.modules) - set(MODULES)
        if unknown:
            raise ValueError(f"unknown modules: {sorted(unknown)}")
        return self

    # --- lookups ------------------------------------------------------------

    def gpio_pin(self, pin: int) -> GpioPin | None:
        return next((g for g in self.gpio if g.pin == pin), None)

    def relay(self, relay: int) -> Relay | None:
        return next((r for r in self.relays if r.relay == relay), None)

    def uart_port(self, port: int) -> UartPort | None:
        return next((u for u in self.uart if u.port == port), None)

    def adc_channel(self, channel: int) -> AdcChannel | None:
        return next((a for a in self.adc if a.channel == channel), None)

    def i2c_bus(self, bus: int) -> I2cBus | None:
        return next((b for b in self.i2c if b.bus == bus), None)

    def outputs(self) -> list[GpioPin]:
        return [g for g in self.gpio if g.mode == "out"]

    @property
    def hash(self) -> str:
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()[:12]


def load_profile(path: str | Path) -> FixtureProfile:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return FixtureProfile.model_validate(data)
