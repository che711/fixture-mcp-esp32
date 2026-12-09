"""cpu_load: the matrix (and other) jobs on the fixture's own cores."""

from __future__ import annotations

import pytest

from fixture_mcp.bridge import Dispatcher
from fixture_mcp.contract import reference
from fixture_mcp.errors import ErrorCode, FixtureError


@pytest.mark.parametrize("kind", sorted(reference.JOBS))
async def test_every_job_gives_the_known_answer(fx: Dispatcher, kind: str) -> None:
    result = await fx.call("cpu_load", {"kind": kind, "seconds": 1, "cores": [1]})
    assert result["answer_ok"] is True and result["errors"] == 0
    assert result["reference_match"] is True
    assert result["iterations"] >= 1


async def test_matmul_on_both_cores(fx: Dispatcher) -> None:
    result = await fx.call("cpu_load", {"kind": "matmul", "seconds": 2, "cores": [1, 0]})
    assert result["cores"] == [0, 1]
    assert len(result["iterations_per_core"]) == 2
    assert result["iterations"] == sum(result["iterations_per_core"])
    assert result["elapsed_ms"] >= 2000


@pytest.mark.sim_only
async def test_double_and_low_clock_are_slower(fx: Dispatcher) -> None:
    base = {"kind": "matmul", "seconds": 2, "cores": [1]}
    fast = await fx.call("cpu_load", base)
    double = await fx.call("cpu_load", {**base, "precision": "double"})
    slow_clock = await fx.call("cpu_load", {**base, "cpu_mhz": 80})
    assert double["iterations"] < fast["iterations"]
    assert slow_clock["iterations"] < fast["iterations"]
    assert double["answer"] == reference.expected("matmul", "double")


async def test_duration_above_the_profile_limit_is_refused(fx: Dispatcher) -> None:
    # 45 s passes the schema (<= 60) but not the profile limit (30)
    with pytest.raises(FixtureError) as err:
        await fx.call("cpu_load", {"kind": "pi", "seconds": 45, "cores": [0]})
    assert err.value.code == ErrorCode.LIMIT_EXCEEDED
    assert err.value.details == {"seconds": 45, "limit": 30}


async def test_disabled_module_tool_is_unknown(fx: Dispatcher) -> None:
    with pytest.raises(FixtureError) as err:
        await fx.call("power_status", {})
    assert err.value.code == ErrorCode.UNKNOWN_TOOL
