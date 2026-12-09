"""Faults the simulator can inject. Used for the 'device does not respond' tasks."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

FAULTS: dict[str, str] = {
    "no_boot": "device prints the ROM line and stops; ready pin never goes high",
    "brownout": "device rail sags to 2650 mV; the device resets in a loop",
    "rail_short": "device rail collapses to ~35 mV when powered; the relay guard trips",
    "i2c_missing": "the first I2C device of the device does not answer",
    "uart_noise": "device UART output is garbage, as with a wrong baud rate",
    "compute_error": "cpu_load jobs give wrong answers",
    "hang:<tool>": "the fixture board stops answering this tool, as with a firmware hang",
}


@dataclass(frozen=True)
class Faults:
    no_boot: bool = False
    brownout: bool = False
    rail_short: bool = False
    i2c_missing: bool = False
    uart_noise: bool = False
    compute_error: bool = False
    hang: frozenset[str] = field(default_factory=frozenset)

    def names(self) -> list[str]:
        flags = [name for name in FAULTS if ":" not in name and getattr(self, name)]
        return flags + [f"hang:{tool}" for tool in sorted(self.hang)]


def parse_faults(items: Iterable[str] | None) -> Faults:
    flags: dict[str, bool] = {}
    hang: set[str] = set()
    for item in items or ():
        item = item.strip()
        if item.startswith("hang:") and len(item) > 5:
            hang.add(item[5:])
        elif item in FAULTS and ":" not in item:
            flags[item] = True
        else:
            raise ValueError(f"unknown fault '{item}'; known: {', '.join(FAULTS)}")
    return Faults(**flags, hang=frozenset(hang))
