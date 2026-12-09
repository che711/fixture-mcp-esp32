"""Every tool call goes through here: schema -> profile rules -> timeout -> board -> journal."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from pydantic import ValidationError

from fixture_mcp import __version__
from fixture_mcp.bridge.backends.base import Backend
from fixture_mcp.bridge.journal import Journal, new_run_id
from fixture_mcp.contract import ToolSpec, available_tools, get_tool, parse_params
from fixture_mcp.contract import models as m
from fixture_mcp.contract import reference
from fixture_mcp.errors import ErrorCode, FixtureError
from fixture_mcp.policy import check_call
from fixture_mcp.profile import FixtureProfile
from fixture_mcp.protocol import PROTOCOL_VERSION

LINK_MARGIN_MS = 500  # bridge waits this much longer than the board's own timeout
CONTROL_TIMEOUT_S = 3.0


class Dispatcher:
    """One run: opens a board session on start, rolls the board back on stop."""

    def __init__(
        self,
        backend: Backend,
        profile: FixtureProfile,
        journal: Journal | None = None,
        *,
        run_id: str | None = None,
        max_run_s: float | None = None,
    ) -> None:
        self.backend = backend
        self.profile = profile
        self.run_id = run_id or new_run_id()
        self.journal = journal if journal is not None else Journal()
        self.max_run_s = max_run_s if max_run_s is not None else profile.limits.max_run_s
        self.hello: dict[str, Any] = {}
        self.broken = False
        self.calls = 0
        self.failed = 0
        self._lock = asyncio.Lock()  # the board serves one call at a time

    # --- run lifecycle ----------------------------------------------------------

    async def start(self) -> Dispatcher:
        self.hello = await self.backend.connect()
        try:
            if self.hello.get("protocol") != PROTOCOL_VERSION:
                raise FixtureError(
                    ErrorCode.PROTOCOL_ERROR,
                    f"board speaks protocol {self.hello.get('protocol')}, bridge speaks {PROTOCOL_VERSION}",
                    stage="bridge",
                )
            if self.hello.get("profile_hash") != self.profile.hash:
                raise FixtureError(
                    ErrorCode.PROFILE_MISMATCH,
                    "the board was built for another fixture profile",
                    {"board": self.hello.get("profile_hash"), "bridge": self.profile.hash},
                    stage="bridge",
                )
            await self.backend.request(
                "session.begin", {"run_id": self.run_id, "max_run_s": self.max_run_s}, CONTROL_TIMEOUT_S
            )
        except FixtureError:
            await self.backend.close()
            raise
        self.journal.run_start(
            run_id=self.run_id,
            backend=self.backend.name,
            fixture=self.profile.name,
            profile_hash=self.profile.hash,
            firmware=self.hello.get("firmware"),
            protocol=PROTOCOL_VERSION,
            max_run_s=self.max_run_s,
            bridge=__version__,
        )
        return self

    async def stop(self) -> None:
        if not self.broken:
            try:
                await self.backend.request("session.end", {}, CONTROL_TIMEOUT_S)
                self.journal.event("session_end", rolled_back=True)
            except FixtureError as exc:
                self.journal.event("session_end_failed", error=exc.to_dict())
        await self.backend.close()
        self.journal.run_end(run_id=self.run_id, calls=self.calls, failed=self.failed)
        self.journal.close()

    async def __aenter__(self) -> Dispatcher:
        return await self.start()

    async def __aexit__(self, *exc: object) -> None:
        await self.stop()

    def tools(self) -> list[ToolSpec]:
        return list(available_tools(self.profile.modules).values())

    # --- calls ----------------------------------------------------------------------

    async def call(self, tool: str, params: dict[str, Any] | None = None, *, source: str = "api") -> dict[str, Any]:
        async with self._lock:
            self.calls += 1
            seq = self.calls
            started = time.perf_counter()
            logged_params: Any = params if params is not None else {}
            try:
                spec = get_tool(tool, self.profile.modules, stage="bridge")
                parsed = parse_params(spec, params, stage="bridge")
                logged_params = parsed.model_dump(mode="json")
                check_call(self.profile, spec, parsed, stage="bridge")
                result = self._local(spec) if spec.local else await self._remote(spec, parsed)
            except FixtureError as exc:
                self.failed += 1
                self.journal.call(
                    seq=seq,
                    tool=tool,
                    source=source,
                    params=logged_params,
                    ok=False,
                    error=exc.to_dict(),
                    duration_ms=(time.perf_counter() - started) * 1000,
                )
                raise
            self.journal.call(
                seq=seq,
                tool=tool,
                source=source,
                params=logged_params,
                ok=True,
                result=result,
                duration_ms=(time.perf_counter() - started) * 1000,
            )
            return result

    async def _remote(self, spec: ToolSpec, params: m.Params) -> dict[str, Any]:
        if self.broken:
            raise FixtureError(
                ErrorCode.BOARD_UNREACHABLE,
                "the link to the board was dropped earlier in this run; the board rolled back - start a new run",
                stage="bridge",
            )
        timeout_ms = spec.timeout_ms(params)
        args = {"tool": spec.name, "params": params.model_dump(mode="json"), "timeout_ms": timeout_ms}
        try:
            raw = await self.backend.request("call", args, (timeout_ms + LINK_MARGIN_MS) / 1000)
        except FixtureError as exc:
            if exc.stage == "bridge" and exc.code in (ErrorCode.TIMEOUT, ErrorCode.BOARD_UNREACHABLE):
                await self._drop_link(exc)
            raise
        try:
            result = spec.result.model_validate(raw).model_dump(mode="json")
        except ValidationError as exc:
            raise FixtureError(
                ErrorCode.PROTOCOL_ERROR,
                f"board answer for {spec.name} does not match the contract",
                {"errors": [e["msg"] for e in exc.errors()]},
                stage="bridge",
            ) from None
        if isinstance(params, m.CpuLoadParams):
            result["reference_match"] = reference.matches(params.kind, result["answer"], params.precision)
        return result

    async def _drop_link(self, cause: FixtureError) -> None:
        if self.broken:
            return
        self.broken = True
        await self.backend.abort()
        self.journal.event("link_dropped", cause=cause.to_dict())

    def _local(self, spec: ToolSpec) -> dict[str, Any]:
        if spec.name != "fixture_info":
            raise FixtureError(ErrorCode.INTERNAL, f"no local handler for {spec.name}", stage="bridge")
        p = self.profile
        info = m.FixtureInfoResult(
            fixture=p.name,
            board=p.board,
            firmware=str(self.hello.get("firmware", "")),
            protocol=PROTOCOL_VERSION,
            profile_hash=p.hash,
            run_id=self.run_id,
            tools=sorted(available_tools(p.modules)),
            modules=list(p.modules),
            gpio=[
                m.InfoGpio(pin=g.pin, name=g.name, mode=g.mode, default=g.default if g.mode == "out" else None)
                for g in p.gpio
            ],
            relays=[m.InfoRelay(relay=r.relay, name=r.name, guard=r.guard.text() if r.guard else None) for r in p.relays],
            uart=[m.InfoUart(port=u.port, name=u.name, baud=u.baud) for u in p.uart],
            adc=[m.InfoAdc(channel=a.channel, name=a.name, gpio=a.gpio, divider=a.divider) for a in p.adc],
            i2c=[m.InfoI2c(bus=b.bus, name=b.name, freq_hz=b.freq_hz) for b in p.i2c],
            limits={**p.limits.model_dump(), "max_run_s": self.max_run_s},
        )
        return info.model_dump(mode="json")
