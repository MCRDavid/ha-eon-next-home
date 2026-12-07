"""Tests for the Battery Level and Car Charge Limit sensors."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.core import HomeAssistant

from custom_components.eon_next_home import sensor as s
from custom_components.eon_next_home.const import DOMAIN, QUERY_EV_DATA

DEVICE = {"identifiers": {(DOMAIN, "A-1")}}
READ_AT = "2026-12-04T21:50:00+00:00"


def _data(status):
    return {"devices": [{"deviceType": "ELECTRIC_VEHICLES", "status": status}]}


FULL = _data(
    {
        "stateOfCharge": {"value": "65.00", "timestamp": READ_AT},
        "stateOfChargeLimit": {"upperSocLimit": 80},
    }
)


def _sensor(key, data):
    coordinator = SimpleNamespace(data=data, account_number="A-1", device_info=DEVICE)
    description = next(d for d in s.SENSOR_DESCRIPTIONS if d.key == key)
    return s.EonNextEVSensor(coordinator, description)


def test_battery_level() -> None:
    sensor = _sensor("battery_level", FULL)
    assert sensor.unique_id == "A-1_battery_level"
    assert sensor.name == "Battery Level"
    assert sensor.device_class is SensorDeviceClass.BATTERY
    assert sensor.state_class is SensorStateClass.MEASUREMENT
    assert sensor.native_unit_of_measurement == "%"
    assert sensor.native_value == 65.0
    assert sensor.extra_state_attributes == {"reading_at": READ_AT}


def test_car_charge_limit() -> None:
    sensor = _sensor("car_charge_limit", FULL)
    assert sensor.unique_id == "A-1_car_charge_limit"
    assert sensor.name == "Car Charge Limit"
    assert sensor.native_unit_of_measurement == "%"
    assert sensor.native_value == 80
    assert sensor.extra_state_attributes is None


@pytest.mark.parametrize(
    "data",
    [
        None,
        {},
        {"devices": [{"deviceType": "ELECTRIC_VEHICLES"}]},
        _data(None),
        _data({}),
        _data({"stateOfCharge": None, "stateOfChargeLimit": None}),
        _data({"stateOfCharge": {"value": None}, "stateOfChargeLimit": {}}),
    ],
)
@pytest.mark.parametrize("key", ["battery_level", "car_charge_limit"])
def test_unknown_when_eon_does_not_report_it(key, data) -> None:
    assert _sensor(key, data).native_value is None


def test_a_reading_that_is_not_a_number_is_unknown() -> None:
    data = _data({"stateOfCharge": {"value": "x", "timestamp": READ_AT}})
    assert _sensor("battery_level", data).native_value is None


async def test_setup_creates_both(hass: HomeAssistant) -> None:
    ev = SimpleNamespace(
        has_ev=True, data=FULL, account_number="A-1", device_info=DEVICE
    )
    hass.data.setdefault(DOMAIN, {})["E1"] = SimpleNamespace(
        ev=ev,
        history=None,
        tariffs=SimpleNamespace(data={}),
        consumption=SimpleNamespace(fuels=[]),
    )
    added = []
    await s.async_setup_entry(hass, SimpleNamespace(entry_id="E1"), added.extend)
    ids = [e.unique_id for e in added]
    assert ids.count("A-1_battery_level") == 1
    assert ids.count("A-1_car_charge_limit") == 1


def test_the_ev_query_already_asks_for_both() -> None:
    # No extra requests: the main EV poll carries both values
    assert "stateOfCharge { value timestamp }" in QUERY_EV_DATA
    assert "stateOfChargeLimit { upperSocLimit }" in QUERY_EV_DATA
