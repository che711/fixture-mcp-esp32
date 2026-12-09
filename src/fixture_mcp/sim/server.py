"""The simulator as a network board: same TCP protocol as the firmware."""

from __future__ import annotations

import asyncio
import contextlib

from fixture_mcp.errors import ErrorCode, FixtureError
from fixture_mcp.protocol import DEFAULT_PORT, MAX_LINE, decode, encode, fail
from fixture_mcp.sim.board import SimBoard


class SimTcpServer:
    """Serves one client at a time. A dropped link rolls the board back."""

    def __init__(self, board: SimBoard, host: str = "127.0.0.1", port: int = DEFAULT_PORT) -> None:
        self.board = board
        self.host = host
        self.port = port
        self._server: asyncio.Server | None = None
        self._client: asyncio.StreamWriter | None = None

    async def start(self) -> SimTcpServer:
        self.board.idle_check = True
        self._server = await asyncio.start_server(self._serve_client, self.host, self.port, limit=MAX_LINE)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def serve_forever(self) -> None:
        if self._server is None:
            await self.start()
        assert self._server is not None
        async with self._server:
            await self._server.serve_forever()

    async def stop(self) -> None:
        if self._client is not None:
            self._client.close()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
        await self.board.disconnect("server_stop")
        await self.board.close()

    async def _serve_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._client is not None:
            writer.write(encode(fail(None, FixtureError(ErrorCode.BUSY, "another client holds the board"), 0)))
            with contextlib.suppress(ConnectionError):
                await writer.drain()
            writer.close()
            return
        self._client = writer
        self.board.on_drop = lambda reason: writer.close()
        reason = "disconnect"
        read_task: asyncio.Task[bytes] | None = None
        handle_task: asyncio.Task[dict] | None = None
        try:
            while True:
                if read_task is None:
                    read_task = asyncio.create_task(reader.readline())
                line = await read_task
                read_task = None
                if not line:
                    break
                try:
                    message = decode(line)
                except FixtureError as exc:
                    writer.write(encode(fail(None, exc, self.board.t_ms())))
                    await writer.drain()
                    continue
                handle_task = asyncio.create_task(self.board.handle(message))
                read_task = asyncio.create_task(reader.readline())
                done, _ = await asyncio.wait({handle_task, read_task}, return_when=asyncio.FIRST_COMPLETED)
                if handle_task not in done and read_task.result() == b"":
                    break  # link dropped while a call was running
                response = await handle_task
                handle_task = None
                writer.write(encode(response))
                await writer.drain()
        except (ConnectionError, ValueError):
            reason = "link_error"  # ValueError: line longer than MAX_LINE
        finally:
            for task in (read_task, handle_task):
                if task is not None and not task.done():
                    task.cancel()
            await self.board.disconnect(reason)
            self.board.on_drop = None
            self._client = None
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
