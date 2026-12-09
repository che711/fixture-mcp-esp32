#!/usr/bin/env python3
"""Minimal JSON-RPC client for manual checks of the fixture firmware.

Opens a session, runs the given calls in order and closes the session.

    python3 fixture_cli.py 192.168.1.50 sys_info
    python3 fixture_cli.py 192.168.1.50 relay_toggle '{"relay":0,"state":"on"}' \
        uart_read '{"timeout_ms":1000}'
    python3 fixture_cli.py 192.168.1.50 --raw describe   # no session_open/close
"""

import argparse
import json
import socket
import sys

DEFAULT_PORT = 3333


class Fixture:
    def __init__(self, host: str, port: int, timeout: float = 10.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.file = self.sock.makefile("rwb")
        self.next_id = 1

    def call(self, method: str, params: dict | None = None) -> dict:
        req = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            req["params"] = params
        self.next_id += 1
        self.file.write(json.dumps(req).encode() + b"\n")
        self.file.flush()
        line = self.file.readline()
        if not line:
            raise ConnectionError("fixture closed the connection")
        return json.loads(line)

    def close(self) -> None:
        self.file.close()
        self.sock.close()


def parse_calls(items: list[str]) -> list[tuple[str, dict | None]]:
    calls = []
    i = 0
    while i < len(items):
        method = items[i]
        params = None
        if i + 1 < len(items) and items[i + 1].lstrip().startswith("{"):
            params = json.loads(items[i + 1])
            i += 1
        calls.append((method, params))
        i += 1
    return calls


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("host")
    ap.add_argument("calls", nargs="+", help="method [json-params] [method [json-params] ...]")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--token", default="")
    ap.add_argument("--raw", action="store_true", help="do not wrap calls in session_open/session_close")
    args = ap.parse_args()

    fx = Fixture(args.host, args.port)
    failed = False
    try:
        calls = parse_calls(args.calls)
        if not args.raw:
            open_params = {"client": "fixture_cli"}
            if args.token:
                open_params["token"] = args.token
            calls = [("session_open", open_params), *calls, ("session_close", None)]
        for method, params in calls:
            resp = fx.call(method, params)
            print(json.dumps(resp, ensure_ascii=False))
            failed |= "error" in resp
    finally:
        fx.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
