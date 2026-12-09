"""What the bridge needs from a board link."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class Backend(ABC):
    """A link to one board: the simulator in-process, or a board (real or simulated) over TCP."""

    name: str = "backend"

    @abstractmethod
    async def connect(self) -> dict[str, Any]:
        """Open the link and return the board's `hello` result."""

    @abstractmethod
    async def request(self, op: str, args: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        """Send one protocol request and return its result, or raise FixtureError."""

    @abstractmethod
    async def abort(self) -> None:
        """Drop the link after a timeout. The board rolls back on its side."""

    @abstractmethod
    async def close(self) -> None:
        """Close the link normally."""
