"""Tests for the meter register reading sensors."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.eon_next_home.const import DOMAIN
from custom_components.eon_next_home.meter_readings import (
    METER_READING_SCAN_INTERVAL,
    QUERY_READINGS,
    meter_unit,
    parse_latest_reading,
    parse_meters,
)
from test_energy import FakeKraken, _setup

UTC = timezone.utc
ELEC = "sensor.e_on_next_energy_electricity_meter_reading"
GAS = "sensor.e_on_next_energy_gas_meter_reading"


def _read(read_at: str, *values: str | None, source: str = "SMART") -> dict:
    return {
        "node": {
            "readAt": read_at,
            "source": source,
            "readingSource": "SMART_METER_READING",
            "registers": [{"name": f"R{i}", "value": v} for i, v in enumerate(values, 1)],
        }
    }


METERS = {
    "account": {
        "properties": [
            {
                "electricityMeterPoints": [
                    {"direction": "IMPORT", "meters": [{"id": "101", "consumptionUnits": "kWh"}]},
                    {"direction": "EXPORT", "meters": [{"id": "102", "consumptionUnits": "kWh"}]},
                ],
                "gasMeterPoints": [{"meters": [{"id": "201", "consumptionUnits": "m³"}]}],
            }
        ]
    }
}


class FakeMeterKraken(FakeKraken):
    """FakeKraken that also answers the meter and register reading queries."""

    def __init__(self) -> None:
        super().__init__()
        self.meters = METERS
        self.reads: dict[str, list[dict]] = {
            "101": [
                _read("2026-12-03T00:00:00+00:00", "12345.6"),
                _read("2026-12-01T00:00:00+00:00", "12300.1", source="OPENING"),
            ],
            "201": [_read("2026-12-02T00:00:00+00:00", "4321.25")],
        }
        self.reading_calls: list[tuple[str, str]] = []

    async def query(self, _self, query: str, variables: dict | None = None) -> dict:
        variables = variables or {}
        if "GetMeters" in query:
            return self.meters
        for fuel, text in QUERY_READINGS.items():
            if query == text:
                meter_id = variables["meterId"]
                assert variables["accountNumber"] == "A-1234ABCD"
                self.reading_calls.append((fuel, meter_id))
                return {f"{fuel}MeterReadings": {"edges": self.reads.get(meter_id, [])}}
        return await super().query(_self, query, variables)


def test_parse_meters_skips_export_and_missing_ids() -> None:
    """Export meter points and meters without an id are left out."""
    data = {
        "account": {
            "properties": [
                *METERS["account"]["properties"],
                {"electricityMeterPoints": [{"meters": [{"id": None}, {"id": 7}]}]},
            ]
        }
    }
    assert parse_meters(data) == {
        "electricity": [{"id": "101", "units": "kWh"}, {"id": "7", "units": None}],
        "gas": [{"id": "201", "units": "m³"}],
    }
    assert parse_meters({}) == {"electricity": [], "gas": []}


def test_meter_unit() -> None:
    """Electricity is always kWh; gas follows the meter, None if unrecognised."""
    assert meter_unit("electricity", None) == "kWh"
    assert meter_unit("gas", "m³") == "m³"
    assert meter_unit("gas", " m3 ") == "m³"
    assert meter_unit("gas", "ft³") == "ft³"
    assert meter_unit("gas", "hcf") is None
    assert meter_unit("gas", None) is None


def test_parse_latest_reading_picks_newest_whatever_the_order() -> None:
    """The newest usable read wins, whichever order Kraken lists them in."""
    data = {
        "electricityMeterReadings": {
            "edges": [
                _read("2026-11-01T00:00:00+00:00", "100"),
                _read("2026-12-01T00:00:00+00:00", "300"),
                _read("2026-11-15T00:00:00+00:00", "200"),
                # Newer, but unusable: no value, no registers, no date
                _read("2026-12-04T00:00:00+00:00", None),
                _read("2026-12-04T00:00:00+00:00"),
                _read("", "999"),
                None,
            ]
        }
    }
    reading = parse_latest_reading("electricity", data, "kWh")
    assert reading.value == 300
    assert reading.read_at == datetime(2026, 12, 1, tzinfo=UTC)
    assert reading.unit == "kWh"
    assert reading.source == "SMART"
    assert reading.reading_source == "SMART_METER_READING"
    assert reading.registers == [{"name": "R1", "value": 300.0}]


def test_parse_latest_reading_same_time_keeps_first() -> None:
    """Two reads at the same instant: the first listed is kept."""
    data = {
        "gasMeterReadings": {
            "edges": [
                _read("2026-12-01T00:00:00+00:00", "1"),
                _read("2026-12-01T00:00:00+00:00", "2"),
            ]
        }
    }
    assert parse_latest_reading("gas", data, "m³").value == 1


def test_parse_latest_reading_sums_registers() -> None:
    """A two-rate meter's state is the total of its registers."""
    data = {"electricityMeterReadings": {"edges": [_read("2026-12-01T00:00:00Z", "10.0004", "20.0004")]}}
    reading = parse_latest_reading("electricity", data, "kWh")
    assert reading.value == 30.001
    assert [r["value"] for r in reading.registers] == [10.0004, 20.0004]


def test_parse_latest_reading_empty() -> None:
    """No reads gives None."""
    assert parse_latest_reading("gas", {}, "m³") is None
    assert parse_latest_reading("gas", {"gasMeterReadings": None}, "m³") is None
    assert parse_latest_reading("gas", {"gasMeterReadings": {"edges": [_read("x", "1")]}}, "m³") is None


async def test_meter_reading_sensors(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations, freezer
) -> None:
    """Each fuel gets a sensor with the latest register read and its details."""
    freezer.move_to("2026-12-05T02:00:00+00:00")
    fake = FakeMeterKraken()
    entry = await _setup(hass, fake)

    elec = hass.states.get(ELEC)
    assert elec is not None, [s.entity_id for s in hass.states.async_all()]
    assert float(elec.state) == pytest.approx(12345.6)
    assert elec.attributes["unit_of_measurement"] == "kWh"
    assert elec.attributes["device_class"] == "energy"
    assert "state_class" not in elec.attributes
    assert elec.attributes["read_at"] == "2026-12-03T00:00:00+00:00"
    assert elec.attributes["source"] == "SMART"
    assert elec.attributes["reading_source"] == "SMART_METER_READING"
    assert elec.attributes["registers"] == [{"name": "R1", "value": 12345.6}]

    gas = hass.states.get(GAS)
    assert float(gas.state) == pytest.approx(4321.25)
    assert gas.attributes["unit_of_measurement"] == "m³"
    assert gas.attributes["device_class"] == "gas"
    assert "state_class" not in gas.attributes

    # The export meter is never asked for readings
    assert sorted(fake.reading_calls) == [("electricity", "101"), ("gas", "201")]

    # Both sensors sit on the energy device, not the EV one
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    ent = er.async_get(hass).async_get(ELEC)
    assert ent.unique_id == "A-1234ABCD_electricity_meter_reading"
    device = dr.async_get(hass).async_get(ent.device_id)
    assert (DOMAIN, "A-1234ABCD_energy") in device.identifiers

    # A new read appears on the next poll
    fake.reads["101"].insert(0, _read("2026-12-04T00:00:00+00:00", "12360.0"))
    freezer.tick(timedelta(minutes=METER_READING_SCAN_INTERVAL, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    elec = hass.states.get(ELEC)
    assert float(elec.state) == pytest.approx(12360.0)
    assert elec.attributes["read_at"] == "2026-12-04T00:00:00+00:00"
    assert entry.state.value == "loaded"


async def test_meter_reading_newest_across_meters_and_no_reads(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations, freezer
) -> None:
    """With two meters the newest read wins; a meter with no reads is unknown."""
    freezer.move_to("2026-12-05T02:00:00+00:00")
    fake = FakeMeterKraken()
    fake.meters = {
        "account": {
            "properties": [
                {
                    "electricityMeterPoints": [
                        {"direction": "IMPORT", "meters": [{"id": "101"}, {"id": "103"}, {"id": "104"}]}
                    ],
                    "gasMeterPoints": [{"meters": [{"id": "201", "consumptionUnits": "hcf"}]}],
                }
            ]
        }
    }
    fake.reads["103"] = [_read("2026-12-04T12:00:00+00:00", "55.5")]
    fake.reads["104"] = [_read("2026-11-04T12:00:00+00:00", "66.6")]
    await _setup(hass, fake)

    assert float(hass.states.get(ELEC).state) == pytest.approx(55.5)
    # An unknown gas unit: the number without a unit or device class
    gas = hass.states.get(GAS)
    assert float(gas.state) == pytest.approx(4321.25)
    assert "unit_of_measurement" not in gas.attributes
    assert "device_class" not in gas.attributes


async def test_meter_reading_unknown_without_reads(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations, freezer
) -> None:
    """Before E.ON Next holds any read the sensors are unknown, in m³ for gas."""
    freezer.move_to("2026-12-05T02:00:00+00:00")
    fake = FakeMeterKraken()
    fake.reads = {}
    await _setup(hass, fake)

    elec = hass.states.get(ELEC)
    assert elec.state == "unknown"
    assert "read_at" not in elec.attributes
    gas = hass.states.get(GAS)
    assert gas.state == "unknown"
    assert gas.attributes["unit_of_measurement"] == "m³"
    assert gas.attributes["device_class"] == "gas"
