"""Build a board link from a short description: 'sim' or 'tcp://host:port'."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from urllib.parse import urlparse

from fixture_mcp.bridge.backends import Backend, SimBackend, TcpBackend
from fixture_mcp.profile import FixtureProfile
from fixture_mcp.protocol import DEFAULT_PORT
from fixture_mcp.sim import SimBoard, load_dut, parse_faults

DEFAULT_PROFILE = Path("profiles/fixture.yaml")
DEFAULT_DUT = Path("profiles/dut/virtual_dut.yaml")


def make_sim_board(
    profile: FixtureProfile,
    dut_path: str | Path | None = DEFAULT_DUT,
    *,
    faults: Iterable[str] = (),
    seed: int = 42,
    time_scale: float = 1.0,
) -> SimBoard:
    dut = load_dut(dut_path) if dut_path else None
    return SimBoard(profile, dut, faults=parse_faults(faults), seed=seed, time_scale=time_scale)


def make_backend(
    board: str,
    profile: FixtureProfile,
    *,
    dut_path: str | Path | None = DEFAULT_DUT,
    faults: Iterable[str] = (),
    seed: int = 42,
    time_scale: float = 1.0,
) -> Backend:
    if board == "sim":
        return SimBackend(make_sim_board(profile, dut_path, faults=faults, seed=seed, time_scale=time_scale))
    url = urlparse(board)
    if url.scheme == "tcp" and url.hostname:
        if faults:
            raise ValueError("faults are set on the simulator side: fixture sim-board --fault ...")
        return TcpBackend(url.hostname, url.port or DEFAULT_PORT)
    raise ValueError(f"board must be 'sim' or 'tcp://host:port', got {board!r}")
