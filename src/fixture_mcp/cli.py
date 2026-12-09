"""Command line: serve the MCP bridge, run the simulated board, make one-off calls, export the contract."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from fixture_mcp.bridge import Dispatcher, Journal, new_run_id
from fixture_mcp.errors import FixtureError
from fixture_mcp.factory import DEFAULT_DUT, DEFAULT_PROFILE, make_backend, make_sim_board
from fixture_mcp.profile import load_profile
from fixture_mcp.protocol import DEFAULT_PORT
from fixture_mcp.sim import FAULTS, SimTcpServer


def _log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)  # stdout belongs to MCP in `serve`


def _add_sim_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--dut", type=Path, default=DEFAULT_DUT, help="device profile for the simulator")
    p.add_argument("--fault", action="append", default=[], help="inject a simulator fault (repeatable)")
    p.add_argument("--seed", type=int, default=42, help="simulator random seed")
    p.add_argument("--time-scale", type=float, default=1.0, help="simulator time factor (0.1 = 10x faster)")


def _add_bridge_options(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--board",
        default=os.environ.get("FIXTURE_BOARD", "sim"),
        help="'sim' (in-process simulator) or tcp://host:port (board or `fixture sim-board`). Env: FIXTURE_BOARD",
    )
    p.add_argument("--journal-dir", type=Path, default=Path("runs"), help="where run journals are written")
    p.add_argument("--max-run-s", type=float, default=None, help="run time limit (default: from the profile)")
    _add_sim_options(p)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fixture", description=__doc__)
    parser.add_argument("--profile", type=Path, default=DEFAULT_PROFILE, help="fixture profile (YAML)")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the MCP bridge on stdio (one MCP connection = one run)")
    _add_bridge_options(serve)

    board = sub.add_parser("sim-board", help="run the simulated board as a TCP server")
    board.add_argument("--host", default="127.0.0.1")
    board.add_argument("--port", type=int, default=DEFAULT_PORT)
    _add_sim_options(board)

    call = sub.add_parser("call", help="run tool calls in one run: TOOL [JSON] [TOOL [JSON] ...]")
    _add_bridge_options(call)
    call.add_argument("steps", nargs="+", metavar="TOOL_OR_JSON")

    contract = sub.add_parser("contract", help="export or check the generated contract files")
    contract.add_argument("action", choices=["export", "check"])
    contract.add_argument("--dir", type=Path, default=Path("contract"))

    sub.add_parser("faults", help="list simulator faults")
    return parser


def _steps(tokens: list[str]) -> list[tuple[str, dict[str, Any]]]:
    steps: list[tuple[str, dict[str, Any]]] = []
    for token in tokens:
        if token.lstrip().startswith("{"):
            if not steps:
                raise SystemExit("JSON params must follow a tool name")
            steps[-1] = (steps[-1][0], json.loads(token))
        else:
            steps.append((token, {}))
    return steps


async def _serve(args: argparse.Namespace) -> int:
    from fixture_mcp.bridge.server import serve_stdio

    profile = load_profile(args.profile)
    backend = make_backend(
        args.board, profile, dut_path=args.dut, faults=args.fault, seed=args.seed, time_scale=args.time_scale
    )
    run_id = new_run_id()
    journal = Journal.in_dir(args.journal_dir, run_id)
    _log(f"fixture: run {run_id} on {backend.name}, journal {journal.path}")
    await serve_stdio(Dispatcher(backend, profile, journal, run_id=run_id, max_run_s=args.max_run_s))
    return 0


async def _sim_board(args: argparse.Namespace) -> int:
    profile = load_profile(args.profile)
    board = make_sim_board(profile, args.dut, faults=args.fault, seed=args.seed, time_scale=args.time_scale)
    server = await SimTcpServer(board, args.host, args.port).start()
    faults = ", ".join(board.faults.names()) or "none"
    _log(f"fixture: simulated board on tcp://{args.host}:{server.port}, profile {profile.hash}, faults: {faults}")
    try:
        await server.serve_forever()
    finally:
        await server.stop()
    return 0


async def _call(args: argparse.Namespace) -> int:
    profile = load_profile(args.profile)
    steps = _steps(args.steps)
    backend = make_backend(
        args.board, profile, dut_path=args.dut, faults=args.fault, seed=args.seed, time_scale=args.time_scale
    )
    run_id = new_run_id()
    journal = Journal.in_dir(args.journal_dir, run_id)
    failed = 0
    async with Dispatcher(backend, profile, journal, run_id=run_id, max_run_s=args.max_run_s) as fixture:
        for tool, params in steps:
            try:
                result = await fixture.call(tool, params, source="cli")
                print(json.dumps({"tool": tool, "ok": True, "result": result}, ensure_ascii=False))
            except FixtureError as exc:
                failed += 1
                print(json.dumps({"tool": tool, "ok": False, "error": exc.to_dict()}, ensure_ascii=False))
    _log(f"fixture: journal {journal.path}")
    return 1 if failed else 0


def _contract(args: argparse.Namespace) -> int:
    from fixture_mcp.contract import export

    if args.action == "export":
        for path in export.export(args.dir):
            _log(f"written {path}")
        return 0
    outdated = export.check(args.dir)
    for path in outdated:
        _log(f"outdated: {path} (run `fixture contract export`)")
    return 1 if outdated else 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "faults":
            for name, meaning in FAULTS.items():
                print(f"{name:15} {meaning}")
            return 0
        if args.command == "contract":
            return _contract(args)
        runner = {"serve": _serve, "sim-board": _sim_board, "call": _call}[args.command]
        return asyncio.run(runner(args))
    except FixtureError as exc:
        _log(f"fixture: {exc.code}: {exc.message}")
        return 2
    except (ValueError, FileNotFoundError) as exc:
        _log(f"fixture: {exc}")
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
