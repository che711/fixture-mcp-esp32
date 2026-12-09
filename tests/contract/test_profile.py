"""The fixture profile is checked against ESP32-S3 pin rules before anything runs."""

from __future__ import annotations

import copy
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from fixture_mcp.profile import FixtureProfile
from fixture_mcp.sim import load_dut
from tests.conftest import DUT_PATH, PROFILE_PATH


@pytest.fixture
def raw() -> dict[str, Any]:
    return yaml.safe_load(PROFILE_PATH.read_text())


def test_default_profile_is_valid(raw: dict[str, Any]) -> None:
    profile = FixtureProfile.model_validate(raw)
    assert profile.modules == ["load"]
    assert len(profile.hash) == 12


def test_hash_changes_with_wiring(raw: dict[str, Any]) -> None:
    other = copy.deepcopy(raw)
    other["gpio"][1]["pin"] = 15
    assert FixtureProfile.model_validate(raw).hash != FixtureProfile.model_validate(other).hash


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda p: p["gpio"][0].update(pin=0), "strapping"),
        (lambda p: p["gpio"][0].update(pin=19), "USB"),
        (lambda p: p["gpio"][0].update(pin=33), "PSRAM"),
        (lambda p: p["gpio"][0].update(pin=43), "console"),
        (lambda p: p["gpio"][0].update(pin=23), "does not exist"),
        (lambda p: p["gpio"][0].update(pin=12), "already used"),  # relay 0 sits on GPIO12
        (lambda p: p["adc"][0].update(gpio=11), "ADC1"),  # ADC2 does not work with Wi-Fi
        (lambda p: p["gpio"][0].update(drive_ma=40), "drive_ma"),
        (lambda p: p["relays"][0]["guard"].update(adc=5), "not declared"),
        (lambda p: p["relays"][0]["guard"].update(min_mv=4000), "min_mv"),
        (lambda p: p["relays"][1].update(relay=0), "duplicate relay"),
        (lambda p: p["uart"][0].update(name="dut_power"), "unique"),
        (lambda p: p.update(modules=["tinyml"]), "unknown modules"),
    ],
    ids=["strapping", "usb", "psram", "console", "no-such-gpio", "pin-twice", "adc2", "drive", "guard-adc",
         "guard-window", "relay-dup", "name-dup", "module"],
)
def test_bad_profiles_are_refused(raw: dict[str, Any], change: Any, message: str) -> None:
    bad = copy.deepcopy(raw)
    change(bad)
    with pytest.raises(ValidationError, match=message):
        FixtureProfile.model_validate(bad)


def test_device_profile_fits_the_fixture(profile: FixtureProfile) -> None:
    load_dut(DUT_PATH).check_against(profile)


def test_device_wired_to_a_missing_relay_is_refused(profile: FixtureProfile) -> None:
    dut = load_dut(DUT_PATH).model_copy(update={"power_relay": 5})
    with pytest.raises(ValueError, match="power_relay 5"):
        dut.check_against(profile)
