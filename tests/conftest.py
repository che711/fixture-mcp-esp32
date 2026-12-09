"""Shared fixtures.

`make_fixture` builds a started Dispatcher on every backend:
  sim  - simulator in the same process
  tcp  - simulator behind its TCP server, through the real TcpBackend
  real - a real board, only when FIXTURE_BOARD=tcp://host:port is set
Tests that need simulator internals are marked `sim_only` and skip on `real`.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from pathlib import Path
from typing import Any

import pytest

from fixture_mcp.bridge import Dispatcher, Journal
from fixture_mcp.bridge.backends import SimBackend, TcpBackend
from fixture_mcp.factory import make_backend
from fixture_mcp.profile import FixtureProfile, load_profile
from fixture_mcp.sim import DutProfile, SimBoard, SimTcpServer, load_dut, parse_faults

ROOT = Path(__file__).resolve().parents[1]
PROFILE_PATH = ROOT / "profiles" / "fixture.yaml"
DUT_PATH = ROOT / "profiles" / "dut" / "virtual_dut.yaml"
TIME_SCALE = 0.05  # simulated delays run 20x faster in tests

REAL_BOARD = os.environ.get("FIXTURE_BOARD", "")
BACKENDS = ["sim", "tcp"] + (["real"] if REAL_BOARD.startswith("tcp://") else [])

MakeFixture = Callable[..., Awaitable[Dispatcher]]


@pytest.fixture(scope="session")
def profile() -> FixtureProfile:
    return load_profile(PROFILE_PATH)


@pytest.fixture(scope="session")
def dut_profile() -> DutProfile:
    return load_dut(DUT_PATH)


def new_board(
    profile: FixtureProfile, dut: DutProfile | None, faults: Iterable[str] = (), **kwargs: Any
) -> SimBoard:
    kwargs.setdefault("time_scale", TIME_SCALE)
    return SimBoard(profile, dut, faults=parse_faults(faults), seed=42, **kwargs)


@pytest.fixture(params=BACKENDS)
async def make_fixture(
    request: pytest.FixtureRequest, profile: FixtureProfile, dut_profile: DutProfile, tmp_path: Path
) -> AsyncIterator[MakeFixture]:
    """Factory: `await make_fixture(faults=[...], max_run_s=...)` -> started Dispatcher with `.sim` board."""
    backend_kind: str = request.param
    to_stop: list[Any] = []

    async def factory(*, faults: Iterable[str] = (), max_run_s: float | None = None) -> Dispatcher:
        faults = list(faults)
        board: SimBoard | None = None
        if backend_kind == "real":
            if faults or request.node.get_closest_marker("sim_only"):
                pytest.skip("needs the simulator")
            backend = make_backend(REAL_BOARD, profile)
        else:
            board = new_board(profile, dut_profile, faults)
            if backend_kind == "sim":
                backend = SimBackend(board)
            else:
                server = await SimTcpServer(board, "127.0.0.1", 0).start()
                to_stop.append(server)
                backend = TcpBackend("127.0.0.1", server.port)
        journal = Journal(tmp_path / f"journal-{len(to_stop)}.jsonl")
        fixture = await Dispatcher(backend, profile, journal, max_run_s=max_run_s).start()
        fixture.sim = board  # type: ignore[attr-defined]  # None on a real board
        fixture.backend_kind = backend_kind  # type: ignore[attr-defined]
        to_stop.append(fixture)
        return fixture

    yield factory
    for obj in reversed(to_stop):
        await obj.stop()


@pytest.fixture
async def fx(make_fixture: MakeFixture) -> Dispatcher:
    """A started fixture with no faults."""
    return await make_fixture()


async def power_on_and_boot(fx: Dispatcher) -> str:
    """Switch the device on and wait for its boot log. Returns the log."""
    await fx.call("relay_set", {"relay": 0, "state": "on"})
    log = await fx.call("uart_read", {"port": 1, "until": "ready", "timeout_ms": 2000})
    assert log["matched"], log
    return log["data"]


async def ask(fx: Dispatcher, command: str, until: str, timeout_ms: int = 1000) -> dict[str, Any]:
    await fx.call("uart_send", {"port": 1, "data": command})
    return await fx.call("uart_read", {"port": 1, "until": until, "timeout_ms": timeout_ms})
