"""Model of the device under test, driven by the simulated fixture board."""

from __future__ import annotations

import random
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from fixture_mcp.profile import FixtureProfile
from fixture_mcp.sim.faults import Faults

BROWNOUT_MV = 2650
SHORT_MV = 35


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Rail(_Strict):
    adc: int
    mv: int
    noise_mv: int = 10


class Boot(_Strict):
    delay_ms: int = Field(ge=0)
    log: list[str]


class DutProfile(_Strict):
    name: str
    power_relay: int
    reset_gpio: int | None = None
    ready_gpio: int | None = None
    uart_port: int
    i2c_bus: int
    rail: Rail
    boot: Boot
    commands: dict[str, str] = {}
    unknown_command: str = "ERR"
    reply_delay_ms: int = 5
    i2c_addresses: list[int] = []

    def check_against(self, fixture: FixtureProfile) -> None:
        """The device must be wired to things the fixture profile declares."""
        problems = []
        if fixture.relay(self.power_relay) is None:
            problems.append(f"power_relay {self.power_relay} is not in the fixture profile")
        if fixture.adc_channel(self.rail.adc) is None:
            problems.append(f"rail.adc {self.rail.adc} is not in the fixture profile")
        if self.reset_gpio is not None and getattr(fixture.gpio_pin(self.reset_gpio), "mode", None) != "out":
            problems.append(f"reset_gpio {self.reset_gpio} must be an output in the fixture profile")
        if self.ready_gpio is not None and getattr(fixture.gpio_pin(self.ready_gpio), "mode", None) != "in":
            problems.append(f"ready_gpio {self.ready_gpio} must be an input in the fixture profile")
        if fixture.uart_port(self.uart_port) is None:
            problems.append(f"uart_port {self.uart_port} is not in the fixture profile")
        if fixture.i2c_bus(self.i2c_bus) is None:
            problems.append(f"i2c_bus {self.i2c_bus} is not in the fixture profile")
        if problems:
            raise ValueError("device profile does not fit the fixture: " + "; ".join(problems))


def load_dut(path: str | Path) -> DutProfile:
    return DutProfile.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


class DutModel:
    """States: off, booting, running, reset, crashed, boot_loop, shorted.

    Time is passed in from outside (`now`, seconds), so the model is lazy:
    `tick(now)` releases whatever the device has sent since the last call.
    """

    ROM_LINE = "ESP-ROM:esp32s3-20210327"

    def __init__(self, profile: DutProfile, faults: Faults, rng: random.Random, time_scale: float) -> None:
        self.p = profile
        self.faults = faults
        self.rng = rng
        self.scale = time_scale
        self.powered = False
        self.reset_released = True
        self.state = "off"
        self._out: list[tuple[float, bytes]] = []  # (due time, bytes the device will send)
        self._ready_at: float | None = None
        self._next_loop: float | None = None
        self._line = bytearray()

    # --- inputs from the fixture ---------------------------------------------

    def set_power(self, on: bool, now: float) -> None:
        if on == self.powered:
            return
        self.powered = on
        self._reset_runtime()
        if not on:
            self.state = "off"
        elif self.faults.rail_short:
            self.state = "shorted"
        elif self.reset_released:
            self._start_boot(now)
        else:
            self.state = "reset"

    def set_reset_line(self, level: int, now: float) -> None:
        released = level == 1
        if released == self.reset_released:
            return
        self.reset_released = released
        if not self.powered or self.state == "shorted":
            return
        self._reset_runtime()
        if released:
            self._start_boot(now)
        else:
            self.state = "reset"

    def receive(self, data: bytes, now: float) -> None:
        """Bytes from the fixture UART TX. Only a running device listens."""
        if self.state != "running":
            return
        self._line.extend(data)
        while b"\n" in self._line:
            raw, _, rest = bytes(self._line).partition(b"\n")
            self._line = bytearray(rest)
            command = raw.decode("utf-8", errors="replace").strip()
            if not command:
                continue
            reply = self.p.commands.get(command, self.p.unknown_command)
            self._out.append((now + self.p.reply_delay_ms / 1000 * self.scale, (reply + "\n").encode()))

    # --- observations -----------------------------------------------------------

    def tick(self, now: float) -> bytes:
        out = bytearray()
        if self.state == "boot_loop" and self._next_loop is not None:
            period = max(self.p.boot.delay_ms / 1000 * self.scale, 0.001)
            loops = 0
            while self._next_loop <= now and loops < 50:
                out += f"{self.ROM_LINE}\nBrownout detector was triggered\n".encode()
                self._next_loop += period
                loops += 1
        due = [item for item in self._out if item[0] <= now]
        self._out = [item for item in self._out if item[0] > now]
        for _, data in sorted(due, key=lambda item: item[0]):
            out += data
        if self.state == "booting" and self._ready_at is not None and now >= self._ready_at:
            self.state = "crashed" if self.faults.no_boot else "running"
            self._ready_at = None
        if out and self.faults.uart_noise:
            out = bytearray(self.rng.randrange(0x80, 0x100) for _ in out)
        return bytes(out)

    @property
    def ready(self) -> int:
        return 1 if self.state == "running" else 0

    def rail_mv(self) -> float:
        if not self.powered:
            return 0.0
        if self.state == "shorted":
            return float(SHORT_MV)
        if self.faults.brownout:
            return float(BROWNOUT_MV)
        return float(self.p.rail.mv)

    def i2c_addresses(self) -> list[int]:
        if not self.powered or self.state == "shorted":
            return []
        addresses = list(self.p.i2c_addresses)
        if self.faults.i2c_missing and addresses:
            addresses = addresses[1:]
        return sorted(addresses)

    # --- internals ----------------------------------------------------------------

    def _reset_runtime(self) -> None:
        self._out.clear()
        self._line.clear()
        self._ready_at = None
        self._next_loop = None

    def _start_boot(self, now: float) -> None:
        boot_at = now + self.p.boot.delay_ms / 1000 * self.scale
        if self.faults.brownout:
            self.state = "boot_loop"
            self._next_loop = boot_at
            return
        self.state = "booting"
        self._ready_at = boot_at
        if self.faults.no_boot:
            lines = [self.ROM_LINE]
        else:
            lines = list(self.p.boot.log)
            if self.faults.i2c_missing and self.p.i2c_addresses:
                missing = f"0x{self.p.i2c_addresses[0]:02x}"
                lines = [line for line in lines if missing not in line.lower()]
                lines.insert(min(2, len(lines)), f"E (309) app: device at {missing} not responding")
        self._out.append((boot_at, "".join(f"{line}\n" for line in lines).encode()))
