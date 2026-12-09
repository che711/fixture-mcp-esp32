"""The contract itself: schemas, timeouts, kinds, generated files."""

from __future__ import annotations

from typing import Any

import pytest

from fixture_mcp.contract import TOOLS, available_tools, export, parse_params
from fixture_mcp.errors import ErrorCode, FixtureError
from tests.conftest import ROOT

CORE_TOOLS = {"fixture_info", "gpio_set", "gpio_read", "relay_set", "uart_send", "uart_read", "adc_sample", "i2c_scan"}


def test_generated_contract_files_are_up_to_date() -> None:
    assert export.check(ROOT / "contract") == [], "run `fixture contract export`"


def test_core_set_matches_the_spec() -> None:
    assert set(available_tools([])) == CORE_TOOLS
    assert set(available_tools(["power", "load"])) == CORE_TOOLS | {"power_status", "cpu_load"}


def test_relay_tool_is_idempotent() -> None:
    assert "relay_toggle" not in TOOLS
    assert TOOLS["relay_set"].kind == "set" and TOOLS["relay_set"].idempotent


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_every_tool_has_schemas_and_a_timeout(name: str) -> None:
    spec = TOOLS[name]
    schema = spec.input_schema()
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False, "unknown fields must be rejected"
    assert spec.output_schema()["type"] == "object"
    assert spec.timeout_base_ms > 0
    assert spec.description


def test_timeout_grows_with_the_waiting_parameter() -> None:
    read = TOOLS["uart_read"]
    assert read.timeout_ms(parse_params(read, {"port": 1, "timeout_ms": 3000}, "bridge")) == 3500
    load = TOOLS["cpu_load"]
    assert load.timeout_ms(parse_params(load, {"kind": "pi", "seconds": 10, "cores": [0]}, "bridge")) == 13_000


VALID: list[tuple[str, dict[str, Any]]] = [
    ("gpio_set", {"pin": 4, "level": 1}),
    ("gpio_read", {"pin": 48}),
    ("relay_set", {"relay": 0, "state": "off"}),
    ("uart_send", {"port": 1, "data": "PING"}),
    ("uart_send", {"port": 2, "data": "0aff", "encoding": "hex", "newline": False}),
    ("uart_read", {"port": 1}),
    ("uart_read", {"port": 1, "until": "OK", "timeout_ms": 0, "max_bytes": 1}),
    ("adc_sample", {"channel": 7, "samples": 64}),
    ("i2c_scan", {}),
    ("cpu_load", {"kind": "fft", "seconds": 60, "cores": [1, 0], "cpu_mhz": 80, "precision": "double"}),
    ("fixture_info", {}),
]


@pytest.mark.parametrize(("tool", "params"), VALID, ids=[f"{t}-{i}" for i, (t, _) in enumerate(VALID)])
def test_valid_params_pass_the_schema(tool: str, params: dict[str, Any]) -> None:
    parse_params(TOOLS[tool], params, "bridge")


INVALID: list[tuple[str, dict[str, Any], str]] = [
    ("gpio_set", {"pin": -1, "level": 1}, "pin"),
    ("gpio_set", {"pin": 49, "level": 1}, "pin"),
    ("gpio_set", {"pin": "4", "level": 1}, "pin"),  # strict: no string -> int coercion
    ("gpio_set", {"pin": 4.0, "level": 1}, "pin"),
    ("gpio_set", {"pin": 4, "level": 2}, "level"),
    ("gpio_set", {"pin": 4, "level": True}, "level"),
    ("gpio_set", {"pin": 4}, "level"),
    ("gpio_set", {"pin": 4, "level": 1, "force": True}, "force"),  # unknown field
    ("relay_set", {"relay": 0, "state": "toggle"}, "state"),
    ("relay_set", {"relay": 8, "state": "on"}, "relay"),
    ("uart_send", {"port": 0, "data": "x"}, "port"),  # UART0 is the console
    ("uart_send", {"port": 1, "data": ""}, "data"),
    ("uart_send", {"port": 1, "data": "abc", "encoding": "hex"}, "(params)"),
    ("uart_send", {"port": 1, "data": "zz", "encoding": "hex"}, "(params)"),
    ("uart_read", {"port": 1, "timeout_ms": 10_001}, "timeout_ms"),
    ("uart_read", {"port": 1, "max_bytes": 0}, "max_bytes"),
    ("uart_read", {"port": 1, "until": ""}, "until"),
    ("adc_sample", {"channel": 0, "samples": 0}, "samples"),
    ("adc_sample", {"channel": 0, "samples": 65}, "samples"),
    ("i2c_scan", {"bus": 2}, "bus"),
    ("cpu_load", {"kind": "pi", "seconds": 0, "cores": [0]}, "seconds"),
    ("cpu_load", {"kind": "pi", "seconds": 61, "cores": [0]}, "seconds"),
    ("cpu_load", {"kind": "pi", "seconds": 1, "cores": []}, "cores"),
    ("cpu_load", {"kind": "pi", "seconds": 1, "cores": [0, 0]}, "cores"),
    ("cpu_load", {"kind": "pi", "seconds": 1, "cores": [2]}, "cores"),
    ("cpu_load", {"kind": "pi", "seconds": 1, "cores": [0], "cpu_mhz": 100}, "cpu_mhz"),
    ("cpu_load", {"kind": "lu", "seconds": 1, "cores": [0]}, "kind"),
]


@pytest.mark.parametrize(
    ("tool", "params", "field"), INVALID, ids=[f"{t}-{f}-{i}" for i, (t, _, f) in enumerate(INVALID)]
)
def test_invalid_params_are_rejected_with_the_field_named(tool: str, params: dict[str, Any], field: str) -> None:
    with pytest.raises(FixtureError) as err:
        parse_params(TOOLS[tool], params, "bridge")
    assert err.value.code == ErrorCode.INVALID_PARAMS
    assert err.value.stage == "bridge"
    fields = [e["field"] for e in err.value.details["errors"]]
    assert any(f == field or f.startswith(f"{field}.") for f in fields), fields
