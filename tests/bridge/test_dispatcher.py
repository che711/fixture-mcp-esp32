"""Run lifecycle in the bridge: profile check, session, rollback, unreachable board."""

from __future__ import annotations

import pytest

from fixture_mcp.bridge import Dispatcher
from fixture_mcp.bridge.backends import SimBackend, TcpBackend
from fixture_mcp.errors import ErrorCode, FixtureError
from fixture_mcp.profile import FixtureProfile
from fixture_mcp.sim import DutProfile, SimTcpServer
from tests.conftest import MakeFixture, new_board

pytestmark = pytest.mark.sim_only


async def test_board_with_another_profile_is_refused(profile: FixtureProfile, dut_profile: DutProfile) -> None:
    other = profile.model_copy(update={"name": "fixture-v2"})
    board = new_board(other, dut_profile)
    with pytest.raises(FixtureError) as err:
        await Dispatcher(SimBackend(board), profile).start()
    assert err.value.code == ErrorCode.PROFILE_MISMATCH
    assert err.value.details == {"board": other.hash, "bridge": profile.hash}


async def test_unreachable_board(profile: FixtureProfile) -> None:
    with pytest.raises(FixtureError) as err:
        await Dispatcher(TcpBackend("127.0.0.1", 1, connect_timeout_s=0.5), profile).start()
    assert err.value.code == ErrorCode.BOARD_UNREACHABLE


async def test_busy_board_refuses_a_second_bridge(profile: FixtureProfile, dut_profile: DutProfile) -> None:
    server = await SimTcpServer(new_board(profile, dut_profile), "127.0.0.1", 0).start()
    first = await Dispatcher(TcpBackend("127.0.0.1", server.port), profile).start()
    with pytest.raises(FixtureError) as err:
        await Dispatcher(TcpBackend("127.0.0.1", server.port), profile).start()
    assert err.value.code == ErrorCode.BUSY
    await first.stop()
    await server.stop()


async def test_stop_rolls_the_board_back(make_fixture: MakeFixture) -> None:
    fx = await make_fixture()
    await fx.call("relay_set", {"relay": 0, "state": "on"})
    await fx.call("gpio_set", {"pin": 5, "level": 1})
    await fx.stop()
    assert fx.sim.relays == {0: False, 1: False}
    assert fx.sim.gpio_out == {4: 1, 5: 0}
    assert ("rollback", "session_end") in fx.sim.events


async def test_each_run_starts_from_the_initial_state(make_fixture: MakeFixture) -> None:
    fx = await make_fixture()
    assert ("rollback", "session_begin") in fx.sim.events
    assert (await fx.call("gpio_read", {"pin": 5}))["level"] == 0


async def test_run_time_limit_through_the_bridge(make_fixture: MakeFixture) -> None:
    import asyncio

    fx = await make_fixture(max_run_s=0.2)
    await fx.call("relay_set", {"relay": 0, "state": "on"})
    await asyncio.sleep(0.35)
    with pytest.raises(FixtureError) as err:
        await fx.call("gpio_read", {"pin": 6})
    assert err.value.code == ErrorCode.RUN_EXPIRED and err.value.stage == "board"
    assert fx.sim.relays[0] is False
