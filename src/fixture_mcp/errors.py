"""Error codes shared by the bridge, the simulator and (later) the firmware."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

Stage = Literal["bridge", "board"]


class ErrorCode(StrEnum):
    INVALID_PARAMS = "INVALID_PARAMS"  # parameters do not match the tool schema
    UNKNOWN_TOOL = "UNKNOWN_TOOL"  # tool is not in the allowlist (or its module is off)
    NOT_ALLOWED = "NOT_ALLOWED"  # pin/relay/port/channel/bus is not in the fixture profile
    LIMIT_EXCEEDED = "LIMIT_EXCEEDED"  # request goes beyond a limit from the profile
    GUARD_TRIPPED = "GUARD_TRIPPED"  # a measured value left its safe window; output forced off
    TIMEOUT = "TIMEOUT"  # the call did not finish in time
    RUN_EXPIRED = "RUN_EXPIRED"  # the run time limit passed; the board rolled back
    NO_SESSION = "NO_SESSION"  # a tool was called before session.begin
    BUSY = "BUSY"  # another client already holds the board
    LOW_BATTERY = "LOW_BATTERY"  # reserved for the power module
    BOARD_UNREACHABLE = "BOARD_UNREACHABLE"  # no link to the board (or link dropped)
    PROFILE_MISMATCH = "PROFILE_MISMATCH"  # bridge and board use different fixture profiles
    PROTOCOL_ERROR = "PROTOCOL_ERROR"  # malformed message on the wire
    INTERNAL = "INTERNAL"  # bug on the board or in the bridge


ERROR_MEANING: dict[ErrorCode, str] = {
    ErrorCode.INVALID_PARAMS: "Parameters do not match the tool schema (type, range, unknown field).",
    ErrorCode.UNKNOWN_TOOL: "The tool is not in the allowlist, or its module is disabled.",
    ErrorCode.NOT_ALLOWED: "The pin, relay, port, channel or bus is not declared in the fixture profile.",
    ErrorCode.LIMIT_EXCEEDED: "The request goes beyond a limit from the profile (length, duration, run time).",
    ErrorCode.GUARD_TRIPPED: "A guarded measurement left its safe window; the board switched the output off.",
    ErrorCode.TIMEOUT: "The call did not finish within its timeout.",
    ErrorCode.RUN_EXPIRED: "The run time limit passed; the board rolled back to the initial state.",
    ErrorCode.NO_SESSION: "A tool was called before a session was opened.",
    ErrorCode.BUSY: "Another client already holds the board.",
    ErrorCode.LOW_BATTERY: "Battery is too low for this call (power module).",
    ErrorCode.BOARD_UNREACHABLE: "The bridge has no working link to the board.",
    ErrorCode.PROFILE_MISMATCH: "The bridge and the board were built for different fixture profiles.",
    ErrorCode.PROTOCOL_ERROR: "A malformed message arrived on the wire.",
    ErrorCode.INTERNAL: "Unexpected failure inside the board or the bridge.",
}


class FixtureError(Exception):
    """A rejected or failed call. `stage` tells who rejected it: the bridge or the board."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        details: dict[str, Any] | None = None,
        stage: Stage = "board",
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.code = ErrorCode(code)
        self.message = message
        self.details = details or {}
        self.stage: Stage = stage

    def to_dict(self) -> dict[str, Any]:
        return {"code": str(self.code), "message": self.message, "details": self.details, "stage": self.stage}

    @classmethod
    def from_wire(cls, error: dict[str, Any]) -> FixtureError:
        raw_code = str(error.get("code", "INTERNAL"))
        details = dict(error.get("details") or {})
        try:
            code = ErrorCode(raw_code)
        except ValueError:
            code = ErrorCode.INTERNAL
            details["wire_code"] = raw_code
        return cls(code, str(error.get("message", "")), details, stage="board")
