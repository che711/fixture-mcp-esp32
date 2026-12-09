"""Known correct answers of the cpu_load jobs.

The firmware computes the same jobs and checks itself (`answer_ok`). The bridge
checks the board's `answer` again against these PC-side references
(`reference_match`), so a board with a stale reference table is caught too.
"""

from __future__ import annotations

import cmath
import hashlib
import math
from functools import lru_cache
from typing import Literal

Precision = Literal["float", "double"]

PI_TERMS = 200_000
SIEVE_LIMIT = 200_000
MATMUL_N = 32
MATMUL_SEED = 1
SHA256_ROUNDS = 1000
SHA256_INPUT = b"fixture"
FFT_N = 1024
FFT_TONES = ((37, 1.0), (101, 0.5))  # (bin, amplitude)

JOBS: dict[str, str] = {
    "pi": f"Leibniz series, {PI_TERMS} terms: 4 * sum((-1)^k / (2k+1)). Answer: the value.",
    "sieve": f"Sieve of Eratosthenes, count primes below {SIEVE_LIMIT}. Answer: the count.",
    "matmul": (
        f"{MATMUL_N}x{MATMUL_N} matrices A then B filled row by row from xorshift32 (seed {MATMUL_SEED}, "
        "shifts 13/17/5), value = x / 2^32 * 2 - 1. C = A x B. Answer: sum of |C[i][j]|."
    ),
    "sha256": f"SHA-256 applied {SHA256_ROUNDS} times to b'{SHA256_INPUT.decode()}' (digest of digest). Answer: hex.",
    "fft": (
        f"{FFT_N}-point FFT of sin(2*pi*37n/N) + 0.5*sin(2*pi*101n/N). "
        "Answer: the two strongest bins in 1..N/2-1, ascending, as 'a,b'."
    ),
}

# Relative tolerance for jobs with a floating point answer. Naive float32 loops
# land within ~1.2e-6 (pi) and ~2e-7 (matmul) of the double reference.
TOLERANCE: dict[tuple[str, Precision], float] = {
    ("pi", "float"): 1e-5,
    ("pi", "double"): 1e-9,
    ("matmul", "float"): 1e-5,
    ("matmul", "double"): 1e-9,
}


def xorshift32(state: int) -> int:
    x = state
    x ^= (x << 13) & 0xFFFFFFFF
    x ^= x >> 17
    x ^= (x << 5) & 0xFFFFFFFF
    return x & 0xFFFFFFFF


def _pi() -> float:
    return 4.0 * math.fsum((-1.0) ** k / (2 * k + 1) for k in range(PI_TERMS))


def _sieve() -> int:
    flags = bytearray([1]) * SIEVE_LIMIT
    flags[0] = flags[1] = 0
    for i in range(2, math.isqrt(SIEVE_LIMIT - 1) + 1):
        if flags[i]:
            flags[i * i :: i] = bytearray(len(flags[i * i :: i]))
    return sum(flags)


def matmul_inputs() -> tuple[list[list[float]], list[list[float]]]:
    state = MATMUL_SEED
    values: list[float] = []
    for _ in range(2 * MATMUL_N * MATMUL_N):
        state = xorshift32(state)
        values.append(state / 2**32 * 2 - 1)
    n = MATMUL_N
    a = [values[i * n : (i + 1) * n] for i in range(n)]
    b = [values[n * n + i * n : n * n + (i + 1) * n] for i in range(n)]
    return a, b


def _matmul() -> float:
    a, b = matmul_inputs()
    n = MATMUL_N
    cols = [[b[k][j] for k in range(n)] for j in range(n)]
    return math.fsum(abs(math.fsum(x * y for x, y in zip(row, col))) for row in a for col in cols)


def _sha256() -> str:
    digest = SHA256_INPUT
    for _ in range(SHA256_ROUNDS):
        digest = hashlib.sha256(digest).digest()
    return digest.hex()


def fft(values: list[complex]) -> list[complex]:
    """Iterative radix-2 FFT (len must be a power of two)."""
    n = len(values)
    out = list(values)
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j |= bit
        if i < j:
            out[i], out[j] = out[j], out[i]
    size = 2
    while size <= n:
        step = cmath.exp(-2j * math.pi / size)
        for start in range(0, n, size):
            w = 1 + 0j
            for k in range(size // 2):
                u = out[start + k]
                v = out[start + k + size // 2] * w
                out[start + k] = u + v
                out[start + k + size // 2] = u - v
                w *= step
        size *= 2
    return out


def _fft() -> str:
    signal = [
        complex(sum(amp * math.sin(2 * math.pi * tone * n / FFT_N) for tone, amp in FFT_TONES))
        for n in range(FFT_N)
    ]
    spectrum = fft(signal)
    bins = sorted(range(1, FFT_N // 2), key=lambda k: abs(spectrum[k]), reverse=True)[:2]
    return ",".join(str(k) for k in sorted(bins))


@lru_cache(maxsize=None)
def expected_value(kind: str) -> float | int | str:
    return {"pi": _pi, "sieve": _sieve, "matmul": _matmul, "sha256": _sha256, "fft": _fft}[kind]()


def format_answer(kind: str, value: float | int | str, precision: Precision) -> str:
    """How the board writes an answer: floats with 7 (float) or 15 (double) significant digits."""
    if kind in ("pi", "matmul"):
        return format(float(value), ".7g" if precision == "float" else ".15g")
    return str(value)


def expected(kind: str, precision: Precision = "double") -> str:
    return format_answer(kind, expected_value(kind), precision)


def matches(kind: str, answer: str, precision: Precision) -> bool:
    ref = expected_value(kind)
    if kind in ("pi", "matmul"):
        try:
            got = float(answer)
        except ValueError:
            return False
        return math.isclose(got, float(ref), rel_tol=TOLERANCE[(kind, precision)])
    return answer.strip().lower() == str(ref).lower()
