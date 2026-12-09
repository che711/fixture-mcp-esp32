"""Known answers of the cpu_load jobs."""

from __future__ import annotations

import math

import pytest

from fixture_mcp.contract import reference


def test_exact_answers() -> None:
    assert reference.expected("sieve") == "17984"
    assert reference.expected("fft") == "37,101"
    assert len(reference.expected("sha256")) == 64


def test_pi_job_is_the_leibniz_partial_sum() -> None:
    value = reference.expected_value("pi")
    # the partial sum of N terms is off from pi by about 1/N
    assert value == pytest.approx(math.pi, abs=1.0 / reference.PI_TERMS)
    assert value != pytest.approx(math.pi, abs=1e-9)


def test_xorshift32_known_sequence() -> None:
    # first outputs for seed 1 with shifts 13/17/5 (Marsaglia)
    state, seen = 1, []
    for _ in range(3):
        state = reference.xorshift32(state)
        seen.append(state)
    assert seen == [270369, 67634689, 2647435461]


@pytest.mark.parametrize("kind", sorted(reference.JOBS))
@pytest.mark.parametrize("precision", ["float", "double"])
def test_board_formatted_answer_matches(kind: str, precision: str) -> None:
    answer = reference.expected(kind, precision)  # type: ignore[arg-type]
    assert reference.matches(kind, answer, precision)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("kind", "wrong"),
    [("sieve", "17983"), ("fft", "37,102"), ("sha256", "0" * 64), ("pi", "3.14"), ("matmul", "1583.0"), ("pi", "abc")],
)
def test_wrong_answers_do_not_match(kind: str, wrong: str) -> None:
    assert not reference.matches(kind, wrong, "float")


def test_float32_error_fits_the_tolerance() -> None:
    # a float32 board result off by 2e-6 relative must still match; 1e-4 must not
    ref = reference.expected_value("matmul")
    assert reference.matches("matmul", format(ref * (1 + 2e-6), ".7g"), "float")
    assert not reference.matches("matmul", format(ref * (1 + 1e-4), ".7g"), "float")
