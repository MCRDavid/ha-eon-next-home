"""Tests for the meter reading sensors (latest billing read plus usage since)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from test_energy import ACCOUNT, FakeKraken, _setup

from custom_components.eon_next_home.const import (
    DOMAIN,
    METER_READING_SCAN_INTERVAL,
    QUERY_METER_READINGS,
)
from custom_components.eon_next_home.meter_reading import (
    meter_unit,
    parse_billing_read,
    parse_meters,
)

ELEC = "sensor.e_on_next_electricity_meter_meter_reading"
GAS = "sensor.e_on_next_gas_meter_meter_reading"
MPAN = "1200000000001"
MPRN = "9000000001"


def _read(
    read_at: str,
    *values: str | None,
    source: str = "CUSTOMER",
    quarantined: bool = False,
) -> dict:
    return {
        "node": {
            "readAt": read_at,
            "source": source,
            "registers": [
                {"name": "", "value": v, "isQuarantined": quarantined} for v in values
            ],
        }
    }


def _day(start: str, end: str, value: str | None, units: str) -> dict:
    return {
        "node": {
            "value": value,
            "units": units,
            "intervalStart": start,
            "intervalEnd": end,
        }
    }


METERS = {
    "account": {
        "properties": [
            {
                "electricityMeterPoints": [
                    {
                        "mpan": "EXPORTMPAN",
                        "direction": "EXPORT",
                        "meters": [{"id": "102", "consumptionUnits": "kWh"}],
                    },
                    {
                        "mpan": MPAN,
                        "direction": "IMPORT",
                        "meters": [{"id": "101", "consumptionUnits": "kWh"}],
                    },
                ],
                "gasMeterPoints": [
                    {"mprn": MPRN, "meters": [{"id": "201", "consumptionUnits": "m³"}]}
                ],
            }
        ]
    }
}


class FakeMeterKraken(FakeKraken):
    """FakeKraken that also answers the meter, billing read and usage queries."""

    def __init__(self) -> None:
        super().__init__()
        self.reads: dict[str, list[dict]] = {
            "101": [
                _read(
                    "2026-12-01T00:00:00+00:00",
                    "12000.00000",
                    source="CHANGE_OF_SUPPLY",
                )
            ],
            "201": [_read("2026-12-01T04:02:45+00:00", "3000.00000")],
        }
        # Newest first, as Kraken returns them
        self.usage: dict[str, list[dict]] = {
            MPAN: [
                _day(
                    "2026-12-03T00:00:00+00:00",
                    "2026-12-04T00:00:00+00:00",
                    "15.500000000000000000",
                    "KILOWATT_HOURS",
                ),
                _day(
                    "2026-12-02T00:00:00+00:00",
                    "2026-12-03T00:00:00+00:00",
                    "20.000000000000000000",
                    "KILOWATT_HOURS",
                ),
                _day(
                    "2026-12-01T00:00:00+00:00",
                    "2026-12-02T00:00:00+00:00",
                    "10.000000000000000000",
                    "KILOWATT_HOURS",
                ),
            ],
            MPRN: [
                _day(
                    "2026-12-02T00:00:00+00:00",
                    "2026-12-03T00:00:00+00:00",
                    "3.500000000000000000",
                    "METERS_CUBED",
                ),
                _day(
                    "2026-12-01T04:02:45+00:00",
                    "2026-12-02T00:00:00+00:00",
                    "3.000000000000000000",
                    "METERS_CUBED",
                ),
            ],
        }
        self.page_size = 100
        self.usage_calls: list[dict] = []

    async def query(self, _self, query: str, variables: dict | None = None) -> dict:
        variables = variables or {}
        if "GetMeters" in query:
            return METERS
        for fuel, text in QUERY_METER_READINGS.items():
            if query == text:
                assert variables["accountNumber"] == ACCOUNT
                return {
                    f"{fuel}MeterReadings": {
                        "edges": self.reads.get(variables["meterId"], [])
                    }
                }
        if "GetSupplyPointUsage" in query:
            self.usage_calls.append(variables)
            assert (
                variables["marketName"]
                == {MPAN: "GBR_ELECTRICITY", MPRN: "GBR_GAS"}[variables["identifier"]]
            )
            start = dt_util.parse_datetime(variables["startAt"])
            rows = [
                r
                for r in self.usage[variables["identifier"]]
                if dt_util.parse_datetime(r["node"]["intervalEnd"]) > start
            ]
            offset = int(variables["after"] or 0)
            size = min(variables["first"], self.page_size)
            page = rows[offset : offset + size]
            more = offset + len(page) < len(rows)
            return {
                "supplyPoint": {
                    "readings": {
                        "importReadings": {
                            "pageInfo": {
                                "hasNextPage": more,
                                "endCursor": str(offset + len(page)) if more else None,
                            },
                            "edges": page,
                        }
                    }
                }
            }
        return await super().query(_self, query, variables)


async def _no_sleep(_seconds: float) -> None:
    """The frozen test clock never lets the pause between pages elapse."""


def test_parse_meters_picks_import_meters() -> None:
    """Export points, meters without an id and unsupported gas units are skipped."""
    meters = parse_meters(METERS)
    assert {f: (m.meter_id, m.supply_point, m.unit) for f, m in meters.items()} == {
        "electricity": ("101", MPAN, "kWh"),
        "gas": ("201", MPRN, "m³"),
    }
    imperial = {
        "account": {
            "properties": [
                {
                    "gasMeterPoints": [
                        {
                            "mprn": MPRN,
                            "meters": [
                                {"id": None},
                                {"id": "9", "consumptionUnits": "ft³"},
                            ],
                        }
                    ]
                },
                {"electricityMeterPoints": [{"mpan": None, "meters": [{"id": "8"}]}]},
            ]
        }
    }
    assert parse_meters(imperial) == {}
    assert parse_meters({}) == {}


def test_meter_unit() -> None:
    """Electricity is always kWh; gas must be m³."""
    assert meter_unit("electricity", None) == "kWh"
    assert meter_unit("gas", "m³") == "m³"
    assert meter_unit("gas", " m3 ") == "m³"
    assert meter_unit("gas", "ft³") is None
    assert meter_unit("gas", None) is None


def test_parse_billing_read_skips_quarantined_and_unusable() -> None:
    """The newest read that isn't quarantined and has a value wins."""
    connection = {
        "edges": [
            _read("2026-12-04T00:00:00+00:00", "999", quarantined=True),
            _read("2026-12-03T00:00:00+00:00", None),
            _read("", "998"),
            _read("2026-12-02T00:00:00+00:00"),
            None,
            _read("2026-12-01T00:00:00+00:00", "100.5", source="SMART"),
        ]
    }
    value, read_at, source = parse_billing_read(connection)
    assert float(value) == 100.5
    assert read_at == datetime(2026, 12, 1, tzinfo=UTC)
    assert source == "SMART"
    assert parse_billing_read({"edges": []}) is None
    assert parse_billing_read({}) is None


def test_parse_billing_read_rejects_multi_register_meters() -> None:
    """Day/night meters can't be followed: usage doesn't say which register it went on."""
    assert (
        parse_billing_read(
            {"edges": [_read("2026-12-01T00:00:00+00:00", "100", "200")]}
        )
        is None
    )


@patch("custom_components.eon_next_home.energy.asyncio.sleep", _no_sleep)
async def test_meter_reading_sensors(
    recorder_mock,
    hass: HomeAssistant,
    enable_custom_integrations,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Each sensor is the billing read plus the usage since, in the meter's units."""
    freezer.move_to("2026-12-05T02:15:00+00:00")
    fake = FakeMeterKraken()
    with patch(
        "custom_components.eon_next_home.coordinator.EonNextEVCoordinator.async_graphql_query",
        new=lambda self, q, v=None: fake.query(self, q, v),
    ):
        await _setup(hass, fake)

        elec = hass.states.get(ELEC)
        assert elec is not None, [s.entity_id for s in hass.states.async_all()]
        assert float(elec.state) == pytest.approx(12045.5)
        assert elec.attributes["unit_of_measurement"] == "kWh"
        assert elec.attributes["device_class"] == "energy"
        assert elec.attributes["state_class"] == "total_increasing"
        assert elec.attributes["last_meter_read"] == pytest.approx(12000.0)
        assert elec.attributes["last_meter_read_at"] == "2026-12-01T00:00:00+00:00"
        assert elec.attributes["last_meter_read_source"] == "CHANGE_OF_SUPPLY"
        assert elec.attributes["usage_since_read"] == pytest.approx(45.5)
        assert elec.attributes["usage_up_to"] == "2026-12-04T00:00:00+00:00"

        gas = hass.states.get(GAS)
        assert float(gas.state) == pytest.approx(3006.5)
        assert gas.attributes["unit_of_measurement"] == "m³"
        assert gas.attributes["device_class"] == "gas"
        assert gas.attributes["usage_up_to"] == "2026-12-03T00:00:00+00:00"

        # Usage is asked for from the billing read's own time, never the export meter
        gas_call = next(c for c in fake.usage_calls if c["identifier"] == MPRN)
        assert dt_util.parse_datetime(gas_call["startAt"]) == datetime(
            2026, 12, 1, 4, 2, 45, tzinfo=UTC
        )
        assert all(c["identifier"] != "EXPORTMPAN" for c in fake.usage_calls)

        # A new day of usage and then a new billing read are picked up on schedule
        fake.usage[MPAN].insert(
            0,
            _day(
                "2026-12-04T00:00:00+00:00",
                "2026-12-05T00:00:00+00:00",
                "10.000",
                "KILOWATT_HOURS",
            ),
        )
        freezer.tick(timedelta(minutes=METER_READING_SCAN_INTERVAL, seconds=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert float(hass.states.get(ELEC).state) == pytest.approx(12055.5)

        fake.reads["101"].insert(
            0, _read("2026-12-04T00:00:00+00:00", "12046.00000", source="SMART")
        )
        freezer.tick(timedelta(minutes=METER_READING_SCAN_INTERVAL, seconds=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        elec = hass.states.get(ELEC)
        assert float(elec.state) == pytest.approx(12056.0)
        assert elec.attributes["usage_since_read"] == pytest.approx(10.0)


@patch("custom_components.eon_next_home.energy.asyncio.sleep", _no_sleep)
async def test_usage_pages_and_unit_mismatch(
    recorder_mock,
    hass: HomeAssistant,
    enable_custom_integrations,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Usage is summed across pages; usage in the wrong unit leaves that fuel unavailable."""
    freezer.move_to("2026-12-05T02:15:00+00:00")
    fake = FakeMeterKraken()
    fake.page_size = 1
    fake.usage[MPRN][0] = _day(
        "2026-12-02T00:00:00+00:00",
        "2026-12-03T00:00:00+00:00",
        "40.0",
        "KILOWATT_HOURS",
    )
    with patch(
        "custom_components.eon_next_home.coordinator.EonNextEVCoordinator.async_graphql_query",
        new=lambda self, q, v=None: fake.query(self, q, v),
    ):
        await _setup(hass, fake)

    assert float(hass.states.get(ELEC).state) == pytest.approx(12045.5)
    assert sum(c["identifier"] == MPAN for c in fake.usage_calls) == 3
    assert hass.states.get(GAS).state == "unavailable"


@patch("custom_components.eon_next_home.energy.asyncio.sleep", _no_sleep)
async def test_no_billing_read_yet(
    recorder_mock,
    hass: HomeAssistant,
    enable_custom_integrations,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Before the first billing read there is nothing to start from."""
    freezer.move_to("2026-12-05T02:15:00+00:00")
    fake = FakeMeterKraken()
    fake.reads = {"201": [_read("2026-12-06T00:00:00+00:00", "3100")]}
    with patch(
        "custom_components.eon_next_home.coordinator.EonNextEVCoordinator.async_graphql_query",
        new=lambda self, q, v=None: fake.query(self, q, v),
    ):
        await _setup(hass, fake)

    assert hass.states.get(ELEC).state == "unavailable"
    # A read newer than the usage data is the reading as it stands
    gas = hass.states.get(GAS)
    assert float(gas.state) == 3100
    assert gas.attributes["usage_since_read"] == 0
    assert gas.attributes["usage_up_to"] is None
    assert not [c for c in fake.usage_calls if c["identifier"] == MPRN]
    assert DOMAIN in hass.data


@patch("custom_components.eon_next_home.energy.asyncio.sleep", _no_sleep)
async def test_rides_out_a_rate_limit(
    recorder_mock,
    hass: HomeAssistant,
    enable_custom_integrations,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A rate limit keeps the last readings; any other error makes them unavailable."""
    freezer.move_to("2026-12-05T02:15:00+00:00")
    fake = FakeMeterKraken()
    # A day without a value is skipped rather than counted
    fake.usage[MPAN].append(
        _day(
            "2026-12-03T00:00:00+00:00",
            "2026-12-04T00:00:00+00:00",
            None,
            "KILOWATT_HOURS",
        )
    )
    entry = await _setup(hass, fake)
    coordinator = hass.data[DOMAIN][entry.entry_id].meter_readings
    assert float(hass.states.get(ELEC).state) == pytest.approx(12045.5)

    async def fail(message: str) -> None:
        with patch(
            "custom_components.eon_next_home.coordinator.EonNextEVCoordinator.async_graphql_query",
            side_effect=UpdateFailed(message),
        ):
            await coordinator.async_refresh()
            await hass.async_block_till_done()

    await fail("GraphQL errors: Too many requests. (Please try again later.)")
    assert coordinator.last_update_success
    assert float(hass.states.get(ELEC).state) == pytest.approx(12045.5)

    await fail("E.ON Next API error 500: Internal Server Error")
    assert hass.states.get(ELEC).state == "unavailable"
