"""TCP link: to the real ESP32-S3 over Wi-Fi, or to the simulator started with `fixture sim-board`."""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any

from fixture_mcp import protocol
from fixture_mcp.bridge.backends.base import Backend
from fixture_mcp.errors import ErrorCode, FixtureError


class TcpBackend(Backend):
    def __init__(self, host: str, port: int, *, connect_timeout_s: float = 3.0, heartbeat_s: float = 2.0) -> None:
        self.host = host
        self.port = port
        self.name = f"tcp://{host}:{port}"
        self.connect_timeout_s = connect_timeout_s
        self.heartbeat_s = heartbeat_s
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()
        self._id = 0
        self._broken = False
        self._last_io = 0.0
        self._heartbeat: asyncio.Task[None] | None = None

    async def connect(self) -> dict[str, Any]:
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port, limit=protocol.MAX_LINE), self.connect_timeout_s
            )
        except (OSError, TimeoutError) as exc:
            raise FixtureError(
                ErrorCode.BOARD_UNREACHABLE, f"cannot connect to {self.name}: {exc}", stage="bridge"
            ) from None
        hello = await self.request("hello", {}, self.connect_timeout_s)
        self._heartbeat = asyncio.create_task(self._beat())
        return hello

    async def request(self, op: str, args: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        if self._broken or self._writer is None or self._reader is None:
            raise FixtureError(ErrorCode.BOARD_UNREACHABLE, f"no link to {self.name}", stage="bridge")
        async with self._lock:
            self._id += 1
            msg_id = self._id
            try:
                self._writer.write(protocol.encode(protocol.request(msg_id, op, args)))
                await self._writer.drain()
                line = await asyncio.wait_for(self._reader.readline(), timeout_s)
            except TimeoutError:
                raise FixtureError(
                    ErrorCode.TIMEOUT, f"no answer from the board in {timeout_s * 1000:.0f} ms", stage="bridge"
                ) from None
            except (ConnectionError, ValueError) as exc:
                self._broken = True
                raise FixtureError(ErrorCode.BOARD_UNREACHABLE, f"link error: {exc}", stage="bridge") from None
            finally:
                self._last_io = time.monotonic()
            if not line:
                self._broken = True
                raise FixtureError(ErrorCode.BOARD_UNREACHABLE, "the board closed the connection", stage="bridge")
            return protocol.unwrap(protocol.decode(line), msg_id)

    async def _beat(self) -> None:
        """Keep the board's silence timer from rolling the run back while the agent is thinking."""
        while not self._broken:
            await asyncio.sleep(self.heartbeat_s / 4)
            if time.monotonic() - self._last_io < self.heartbeat_s or self._lock.locked():
                continue
            try:
                await self.request("ping", {}, self.heartbeat_s)
            except FixtureError:
                self._broken = True
                return

    async def abort(self) -> None:
        self._broken = True
        await self.close()

    async def close(self) -> None:
        if self._heartbeat is not None:
            self._heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._heartbeat
            self._heartbeat = None
        if self._writer is not None:
            self._writer.close()
            with contextlib.suppress(Exception):
                await self._writer.wait_closed()
            self._writer = None
