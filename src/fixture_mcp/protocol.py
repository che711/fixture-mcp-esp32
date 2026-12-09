"""Wire protocol between the bridge and the board: JSON lines over TCP.

See contract/PROTOCOL.md for the description used to write the firmware.
"""

from __future__ import annotations

import json
from typing import Any

from fixture_mcp.errors import ErrorCode, FixtureError

PROTOCOL_VERSION = 1
DEFAULT_PORT = 3333
MAX_LINE = 8192
OPS = ("hello", "session.begin", "session.end", "ping", "call")


def encode(message: dict[str, Any]) -> bytes:
    return json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n"


def decode(line: bytes) -> dict[str, Any]:
    if len(line) > MAX_LINE:
        raise FixtureError(ErrorCode.PROTOCOL_ERROR, f"line longer than {MAX_LINE} bytes")
    try:
        message = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FixtureError(ErrorCode.PROTOCOL_ERROR, f"not a JSON line: {exc}") from None
    if not isinstance(message, dict):
        raise FixtureError(ErrorCode.PROTOCOL_ERROR, "message must be a JSON object")
    return message


def request(msg_id: int, op: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "id": msg_id, "op": op, "args": args or {}}


def ok(msg_id: Any, result: dict[str, Any], t_ms: int) -> dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "id": msg_id, "ok": True, "result": result, "t_ms": t_ms}


def fail(msg_id: Any, error: FixtureError, t_ms: int) -> dict[str, Any]:
    body = {"code": str(error.code), "message": error.message, "details": error.details}
    return {"v": PROTOCOL_VERSION, "id": msg_id, "ok": False, "error": body, "t_ms": t_ms}


def unwrap(response: dict[str, Any], expected_id: int) -> dict[str, Any]:
    """Return the result of a response or raise the board's error."""
    if response.get("id") is None and response.get("ok") is False and isinstance(response.get("error"), dict):
        # an error the board sends before it reads any request (for example BUSY)
        raise FixtureError.from_wire(response["error"])
    if response.get("id") != expected_id:
        raise FixtureError(
            ErrorCode.PROTOCOL_ERROR,
            f"response id {response.get('id')!r} does not match request id {expected_id}",
            stage="bridge",
        )
    if response.get("ok") is True and isinstance(response.get("result"), dict):
        return response["result"]
    if response.get("ok") is False and isinstance(response.get("error"), dict):
        raise FixtureError.from_wire(response["error"])
    raise FixtureError(ErrorCode.PROTOCOL_ERROR, "response has neither a result nor an error", stage="bridge")
