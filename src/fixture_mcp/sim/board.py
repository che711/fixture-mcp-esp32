"""Simulated fixture board.

It answers the same wire messages as the firmware will, and it holds the same
protection as the firmware: allowlist, schema check, profile rules, relay guard,
per-call timeout, run time limit and rollback. Tests send it raw messages that
bypass the bridge to prove that the board protects itself.
"""

from __future__ import annotations

import asyncio
import random
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fixture_mcp import __version__, chip
from fixture_mcp.contract import ToolSpec, available_tools, get_tool, parse_params
from fixture_mcp.contract import models as m
from fixture_mcp.contract import reference
from fixture_mcp.errors import ErrorCode, FixtureError
from fixture_mcp.policy import check_call
from fixture_mcp.profile import FixtureProfile
from fixture_mcp.protocol import PROTOCOL_VERSION, fail, ok
from fixture_mcp.sim.dut import DutModel, DutProfile
from fixture_mcp.sim.faults import Faults

UART_RX_BUFFER = 4096
POLL_S = 0.002

# Simulated jobs per second on one core at 240 MHz with float. Real numbers come from the board.
CPU_RATE = {"pi": 9.0, "sieve": 30.0, "matmul": 60.0, "sha256": 900.0, "fft": 140.0}
DOUBLE_SLOWDOWN = {"pi": 0.3, "matmul": 0.3, "fft": 0.3}
CORE0_SHARE = 0.9  # core 0 also runs Wi-Fi


@dataclass
class _Session:
    run_id: str
    deadline: float
    last_seen: float


class SimBoard:
    def __init__(
        self,
        profile: FixtureProfile,
        dut: DutProfile | None = None,
        *,
        faults: Faults | None = None,
        seed: int = 42,
        time_scale: float = 1.0,
        idle_timeout_s: float | None = None,
    ) -> None:
        if dut is not None:
            dut.check_against(profile)
        self.profile = profile
        self.faults = faults or Faults()
        self.time_scale = time_scale
        self.rng = random.Random(seed)
        self.dut = DutModel(dut, self.faults, random.Random(seed + 1), time_scale) if dut else None
        self.firmware = f"sim-{__version__}"
        self.idle_timeout_s = idle_timeout_s if idle_timeout_s is not None else profile.limits.idle_timeout_s
        self.idle_check = False  # switched on by the TCP server: only a network link can go silent
        self.on_drop: Callable[[str], None] | None = None

        self.gpio_out: dict[int, int] = {}
        self.relays: dict[int, bool] = {}
        self.uart_rx: dict[int, bytearray] = {}
        self.uart_tx: dict[int, bytearray] = {}
        self.session: _Session | None = None
        self.expired_run: str | None = None
        self.events: list[tuple[str, str]] = []  # ("rollback", reason), ...
        self.busy = 0
        self._watchdog: asyncio.Task[None] | None = None
        self._t0 = time.monotonic()
        self._set_initial_state()

    # --- state ------------------------------------------------------------------

    @staticmethod
    def now() -> float:
        return time.monotonic()

    def t_ms(self) -> int:
        return int((self.now() - self._t0) * 1000)

    def _set_initial_state(self) -> None:
        now = self.now()
        self.gpio_out = {g.pin: g.default for g in self.profile.outputs()}
        self.relays = {r.relay: False for r in self.profile.relays}
        self.uart_rx = {u.port: bytearray() for u in self.profile.uart}
        self.uart_tx = {u.port: bytearray() for u in self.profile.uart}
        if self.dut:
            self.dut.set_power(False, now)
            if self.dut.p.reset_gpio is not None:
                self.dut.set_reset_line(self.gpio_out[self.dut.p.reset_gpio], now)

    def rollback(self, reason: str) -> None:
        """Return every output, relay and buffer to the initial state."""
        self._set_initial_state()
        self.events.append(("rollback", reason))

    # --- wire entry point ---------------------------------------------------------

    async def handle(self, message: dict[str, Any]) -> dict[str, Any]:
        msg_id = message.get("id")
        try:
            if message.get("v") != PROTOCOL_VERSION:
                raise FixtureError(ErrorCode.PROTOCOL_ERROR, f"protocol version must be {PROTOCOL_VERSION}")
            args = message.get("args", {})
            if not isinstance(args, dict):
                raise FixtureError(ErrorCode.PROTOCOL_ERROR, "args must be an object")
            self._touch()
            result = await self._op(str(message.get("op")), args)
            return ok(msg_id, result, self.t_ms())
        except FixtureError as exc:
            exc.stage = "board"
            return fail(msg_id, exc, self.t_ms())
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # a bug must still produce an answer, never a silent board
            return fail(msg_id, FixtureError(ErrorCode.INTERNAL, f"{type(exc).__name__}: {exc}"), self.t_ms())
        finally:
            self._touch()

    async def disconnect(self, reason: str = "disconnect") -> None:
        """The link to the bridge is gone: roll back and forget the session."""
        if self.session is None and self.expired_run is None:
            return
        self.session = None
        self.expired_run = None
        self.rollback(reason)
        self._stop_watchdog()

    async def close(self) -> None:
        self._stop_watchdog()

    # --- protocol operations ------------------------------------------------------

    async def _op(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
        if op == "hello":
            return {
                "firmware": self.firmware,
                "protocol": PROTOCOL_VERSION,
                "board": self.profile.board,
                "fixture": self.profile.name,
                "profile_hash": self.profile.hash,
                "modules": list(self.profile.modules),
                "tools": sorted(n for n, s in available_tools(self.profile.modules).items() if not s.local),
            }
        if op == "session.begin":
            return self._session_begin(args)
        if op == "session.end":
            self.session = None
            self.expired_run = None
            self.rollback("session_end")
            self._stop_watchdog()
            return {"rolled_back": True}
        if op == "ping":
            left = int((self.session.deadline - self.now()) * 1000) if self.session else None
            return {"uptime_ms": self.t_ms(), "run_id": self.session.run_id if self.session else None, "left_ms": left}
        if op == "call":
            return await self._call(args)
        raise FixtureError(ErrorCode.PROTOCOL_ERROR, f"unknown op '{op}'")

    def _session_begin(self, args: dict[str, Any]) -> dict[str, Any]:
        run_id = args.get("run_id")
        max_run_s = args.get("max_run_s")
        if not isinstance(run_id, str) or not run_id:
            raise FixtureError(ErrorCode.INVALID_PARAMS, "run_id must be a non-empty string")
        if isinstance(max_run_s, bool) or not isinstance(max_run_s, int | float) or max_run_s <= 0:
            raise FixtureError(ErrorCode.INVALID_PARAMS, "max_run_s must be a positive number")
        if max_run_s > self.profile.limits.max_run_s:
            raise FixtureError(
                ErrorCode.LIMIT_EXCEEDED,
                f"max_run_s={max_run_s} is above the limit {self.profile.limits.max_run_s}",
                {"max_run_s": max_run_s, "limit": self.profile.limits.max_run_s},
            )
        if self.session is not None:
            raise FixtureError(ErrorCode.BUSY, f"run {self.session.run_id} is still open")
        self.rollback("session_begin")
        now = self.now()
        self.session = _Session(run_id=run_id, deadline=now + max_run_s, last_seen=now)
        self.expired_run = None
        self._start_watchdog()
        return {"run_id": run_id, "max_run_s": max_run_s}

    async def _call(self, args: dict[str, Any]) -> dict[str, Any]:
        self._check_session()
        spec = get_tool(str(args.get("tool")), self.profile.modules, stage="board")
        if spec.local:
            raise FixtureError(ErrorCode.UNKNOWN_TOOL, f"'{spec.name}' is answered by the bridge, not the board")
        params = parse_params(spec, args.get("params"), stage="board")
        check_call(self.profile, spec, params, stage="board")

        limit_ms = spec.timeout_ms(params)
        asked = args.get("timeout_ms")
        if isinstance(asked, int) and not isinstance(asked, bool) and asked > 0:
            limit_ms = min(limit_ms, asked)

        if spec.name in self.faults.hang:
            await asyncio.Event().wait()  # firmware hang: no answer, no own timeout

        self.busy += 1
        try:
            result = await asyncio.wait_for(self._execute(spec, params), limit_ms / 1000)
        except TimeoutError:
            raise FixtureError(
                ErrorCode.TIMEOUT, f"{spec.name} did not finish in {limit_ms} ms", {"timeout_ms": limit_ms}
            ) from None
        finally:
            self.busy -= 1
        self._check_session()  # the run may have expired while the call was running
        return spec.result.model_validate(result).model_dump(mode="json")

    def _check_session(self) -> None:
        if self.expired_run is not None:
            raise FixtureError(ErrorCode.RUN_EXPIRED, f"run {self.expired_run} passed its time limit; board rolled back")
        if self.session is None:
            raise FixtureError(ErrorCode.NO_SESSION, "open a session first (session.begin)")
        if self.now() >= self.session.deadline:
            self._expire()
            raise FixtureError(ErrorCode.RUN_EXPIRED, f"run {self.expired_run} passed its time limit; board rolled back")

    # --- watchdog: run time limit and link silence ------------------------------------

    def _touch(self) -> None:
        if self.session is not None:
            self.session.last_seen = self.now()

    def _expire(self) -> None:
        assert self.session is not None
        self.expired_run = self.session.run_id
        self.session = None
        self.rollback("run_timeout")

    def _start_watchdog(self) -> None:
        if self._watchdog is None or self._watchdog.done():
            self._watchdog = asyncio.get_running_loop().create_task(self._watch())

    def _stop_watchdog(self) -> None:
        task = self._watchdog
        self._watchdog = None
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()

    async def _watch(self) -> None:
        while self.session is not None:
            await asyncio.sleep(0.01)
            session = self.session
            if session is None:
                return
            now = self.now()
            if now >= session.deadline:
                self._expire()
                return
            if self.idle_check and self.busy == 0 and now - session.last_seen > self.idle_timeout_s:
                self.session = None
                self.rollback("idle")
                if self.on_drop:
                    self.on_drop("idle")
                return

    # --- tools ----------------------------------------------------------------------

    async def _execute(self, spec: ToolSpec, params: m.Params) -> dict[str, Any]:
        handler = getattr(self, f"_tool_{spec.name}")
        return await handler(params)

    def _tick(self) -> None:
        if self.dut is None:
            return
        data = self.dut.tick(self.now())
        if data:
            self._uart_push(self.dut.p.uart_port, data)

    def _uart_push(self, port: int, data: bytes) -> None:
        buf = self.uart_rx[port]
        buf.extend(data)
        if len(buf) > UART_RX_BUFFER:
            del buf[: len(buf) - UART_RX_BUFFER]

    def _pin_level(self, pin: int) -> int:
        if pin in self.gpio_out:
            return self.gpio_out[pin]
        if self.dut and pin == self.dut.p.ready_gpio and self.dut.powered:
            return self.dut.ready
        pull = self.profile.gpio_pin(pin).pull  # type: ignore[union-attr]
        return 1 if pull == "up" else 0

    async def _tool_gpio_set(self, p: m.GpioSetParams) -> dict[str, Any]:
        self._tick()
        before = self.gpio_out[p.pin]
        self.gpio_out[p.pin] = p.level
        if self.dut and p.pin == self.dut.p.reset_gpio:
            self.dut.set_reset_line(p.level, self.now())
        self._tick()
        return {"pin": p.pin, "level": self.gpio_out[p.pin], "changed": before != p.level}

    async def _tool_gpio_read(self, p: m.GpioReadParams) -> dict[str, Any]:
        self._tick()
        return {"pin": p.pin, "level": self._pin_level(p.pin)}

    def _relay_write(self, relay: int, on: bool) -> None:
        self.relays[relay] = on
        if self.dut and relay == self.dut.p.power_relay:
            self.dut.set_power(on, self.now())

    async def _tool_relay_set(self, p: m.RelaySetParams) -> dict[str, Any]:
        self._tick()
        relay = self.profile.relay(p.relay)
        assert relay is not None
        on = p.state == "on"
        before = self.relays[p.relay]
        self._relay_write(p.relay, on)
        guard_mv = None
        if on and relay.guard:
            await asyncio.sleep(relay.guard.settle_ms / 1000 * self.time_scale)
            guard_mv = self._measure(relay.guard.adc, 4)["mv"]
            if not relay.guard.min_mv <= guard_mv <= relay.guard.max_mv:
                self._relay_write(p.relay, False)
                raise FixtureError(
                    ErrorCode.GUARD_TRIPPED,
                    f"relay {p.relay} switched off: adc {relay.guard.adc} reads {guard_mv} mV, "
                    f"safe window is {relay.guard.min_mv}..{relay.guard.max_mv} mV",
                    {
                        "relay": p.relay,
                        "channel": relay.guard.adc,
                        "mv": guard_mv,
                        "min_mv": relay.guard.min_mv,
                        "max_mv": relay.guard.max_mv,
                    },
                )
        return {"relay": p.relay, "state": p.state, "changed": before != on, "guard_mv": guard_mv}

    async def _tool_uart_send(self, p: m.UartSendParams) -> dict[str, Any]:
        self._tick()
        payload = p.payload()
        self.uart_tx[p.port].extend(payload)
        if self.dut and p.port == self.dut.p.uart_port:
            self.dut.receive(payload, self.now())
        baud = self.profile.uart_port(p.port).baud  # type: ignore[union-attr]
        await asyncio.sleep(len(payload) * 10 / baud * self.time_scale)
        return {"port": p.port, "bytes_sent": len(payload)}

    async def _tool_uart_read(self, p: m.UartReadParams) -> dict[str, Any]:
        deadline = self.now() + p.timeout_ms / 1000
        until = p.until.encode("utf-8") if p.until else None
        while True:
            self._tick()
            buf = self.uart_rx[p.port]
            taken, matched, timed_out = None, False, False
            pos = buf.find(until) if until else -1
            if until and pos >= 0 and pos + len(until) <= p.max_bytes:
                taken, matched = pos + len(until), True
            elif len(buf) >= p.max_bytes:
                taken = p.max_bytes
            elif self.now() >= deadline:
                taken, timed_out = len(buf), until is not None
            if taken is not None:
                chunk = bytes(buf[:taken])
                del buf[:taken]
                data = chunk.hex() if p.encoding == "hex" else chunk.decode("utf-8", errors="replace")
                return {"port": p.port, "data": data, "bytes": len(chunk), "matched": matched, "timed_out": timed_out}
            await asyncio.sleep(POLL_S)

    def _true_mv(self, channel: int) -> tuple[float, float]:
        """(voltage at the measured point, noise) before the ADC."""
        if self.dut and channel == self.dut.p.rail.adc:
            return self.dut.rail_mv(), float(self.dut.p.rail.noise_mv)
        return 0.0, 3.0

    def _measure(self, channel: int, samples: int) -> dict[str, Any]:
        adc = self.profile.adc_channel(channel)
        assert adc is not None
        true_mv, noise = self._true_mv(channel)
        readings = []
        for _ in range(samples):
            pin_mv = (true_mv + self.rng.gauss(0.0, noise)) / adc.divider
            pin_mv = min(max(round(pin_mv), 0), chip.ADC_PIN_MAX_MV)
            readings.append(round(pin_mv * adc.divider))
        return {
            "channel": channel,
            "name": adc.name,
            "mv": round(statistics.fmean(readings)),
            "min_mv": min(readings),
            "max_mv": max(readings),
            "samples": samples,
        }

    async def _tool_adc_sample(self, p: m.AdcSampleParams) -> dict[str, Any]:
        self._tick()
        await asyncio.sleep(0)
        return self._measure(p.channel, p.samples)

    async def _tool_i2c_scan(self, p: m.I2cScanParams) -> dict[str, Any]:
        self._tick()
        await asyncio.sleep(0.012 * self.time_scale)  # ~112 addresses at 100 kHz
        found = []
        if self.dut and p.bus == self.dut.p.i2c_bus:
            found = [a for a in self.dut.i2c_addresses() if chip.I2C_SCAN_FIRST <= a <= chip.I2C_SCAN_LAST]
        return {"bus": p.bus, "addresses": found, "addresses_hex": [f"0x{a:02x}" for a in found]}

    async def _tool_power_status(self, p: m.PowerStatusParams) -> dict[str, Any]:
        raise FixtureError(ErrorCode.INTERNAL, "the power module is not simulated yet")

    async def _tool_cpu_load(self, p: m.CpuLoadParams) -> dict[str, Any]:
        per_core = []
        for core in p.cores:
            rate = CPU_RATE[p.kind] * p.cpu_mhz / 240
            if p.precision == "double":
                rate *= DOUBLE_SLOWDOWN.get(p.kind, 1.0)
            if core == 0:
                rate *= CORE0_SHARE
            per_core.append(max(1, int(rate * p.seconds)))
        await asyncio.sleep(p.seconds * self.time_scale)
        total = sum(per_core)
        answer = reference.expected(p.kind, p.precision)
        errors = 0
        if self.faults.compute_error:
            errors = max(1, total // 40)
            answer = _corrupt(p.kind, answer)
        return {
            "kind": p.kind,
            "seconds": p.seconds,
            "cores": list(p.cores),
            "cpu_mhz": p.cpu_mhz,
            "precision": p.precision,
            "iterations": total,
            "iterations_per_core": per_core,
            "elapsed_ms": p.seconds * 1000,
            "answer": answer,
            "answer_ok": errors == 0,
            "errors": errors,
            "reference_match": None,
        }


def _corrupt(kind: str, answer: str) -> str:
    """A wrong answer well outside the float tolerance."""
    if kind in ("pi", "matmul"):
        return format(float(answer) * 1.01, ".15g")
    last = answer[-1]
    if last.isdigit():
        return answer[:-1] + str((int(last) + 1) % 10)
    return answer[:-1] + ("a" if last != "a" else "b")
