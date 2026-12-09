"""Hardware simulator: a fake fixture board and a fake device under test."""

from fixture_mcp.sim.board import SimBoard
from fixture_mcp.sim.dut import DutProfile, load_dut
from fixture_mcp.sim.faults import FAULTS, Faults, parse_faults
from fixture_mcp.sim.server import SimTcpServer

__all__ = ["FAULTS", "DutProfile", "Faults", "SimBoard", "SimTcpServer", "load_dut", "parse_faults"]
