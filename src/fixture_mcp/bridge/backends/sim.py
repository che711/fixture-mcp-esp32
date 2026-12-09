"""In-process link to the simulator. Messages still pass through JSON, as on the wire."""

from __future__ import annotations

import asyncio
from typing import Any

from fixture_mcp import protocol
from fixture_mcp.bridge.backends.base import Backend
from fixture_mcp.errors import ErrorCode, FixtureError
from fixture_mcp.sim.board import SimBoard


class SimBackend(Backend):
    name = "sim"

    def __init__(self, board: SimBoard) -> None:
        self.board = board
        self._id = 0
        self._broken = False
        self._stuck: set[asyncio.Future[Any]] = set()

    async def connect(self) -> dict[str, Any]:
        return await self.request("hello", {}, 2.0)

    async def request(self, op: str, args: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        if self._broken:
            raise FixtureError(ErrorCode.BOARD_UNREACHABLE, "link to the simulator was dropped", stage="bridge")
        self._id += 1
        wire = protocol.decode(protocol.encode(protocol.request(self._id, op, args)))
        task = asyncio.ensure_future(self.board.handle(wire))
        try:
            # shield: like a real board, the simulator keeps running when the bridge stops waiting
            response = await asyncio.wait_for(asyncio.shield(task), timeout_s)
        except TimeoutError:
            self._stuck.add(task)
            raise FixtureError(
                ErrorCode.TIMEOUT, f"no answer from the board in {timeout_s * 1000:.0f} ms", stage="bridge"
            ) from None
        return protocol.unwrap(protocol.decode(protocol.encode(response)), self._id)

    async def abort(self) -> None:
        self._broken = True
        await self.board.disconnect("link_lost")
        self._cancel_stuck()

    async def close(self) -> None:
        self._cancel_stuck()
        await self.board.close()

    def _cancel_stuck(self) -> None:
        for task in self._stuck:
            task.cancel()
        self._stuck.clear()
