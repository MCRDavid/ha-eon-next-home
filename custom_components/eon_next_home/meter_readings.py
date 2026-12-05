"""Meter register readings: the cumulative totals shown on the meter's display.

These are the reads E.ON Next bills from (opening, smart and customer reads),
the same list as the website's meter readings page. They arrive at most once a
day and can be weeks apart, so they are exposed as a sensor to check against
the meter and the bill, not as an Energy dashboard source: the half-hourly
statistics in energy.py do that job.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.const import UnitOfEnergy, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import EonNextEVCoordinator

_LOGGER = logging.getLogger(__name__)

# Reads land at most once a day, a day or two late
METER_READING_SCAN_INTERVAL = 6 * 60  # minutes

# Reads to ask for per meter. The newest is used; a few more cover the order
# Kraken lists them in and a reading without a usable value.
READINGS_TO_FETCH = 5

QUERY_METERS = """
query GetMeters($accountNumber: String!) {
  account(accountNumber: $accountNumber) {
    properties {
      electricityMeterPoints {
        direction
        meters(includeInactive: false) { id consumptionUnits }
      }
      gasMeterPoints {
        meters(includeInactive: false) { id consumptionUnits }
      }
    }
  }
}
"""

_READING_FIELDS = f"""(accountNumber: $accountNumber, meterId: $meterId, first: {READINGS_TO_FETCH}) {{
    edges {{ node {{ readAt source readingSource registers {{ name value }} }} }}
  }}"""

QUERY_READINGS = {
    "electricity": (
        "query GetElectricityMeterReadings($accountNumber: String!, $meterId: String!) {"
        f" electricityMeterReadings{_READING_FIELDS} }}"
    ),
    "gas": (
        "query GetGasMeterReadings($accountNumber: String!, $meterId: String!) {"
        f" gasMeterReadings{_READING_FIELDS} }}"
    ),
}

# Meter consumptionUnits -> Home Assistant unit. Electricity is always kWh.
_GAS_UNITS = {
    "m³": UnitOfVolume.CUBIC_METERS,
    "m3": UnitOfVolume.CUBIC_METERS,
    "ft³": UnitOfVolume.CUBIC_FEET,
    "ft3": UnitOfVolume.CUBIC_FEET,
}


@dataclass(frozen=True)
class MeterReading:
    """The latest register reading for one fuel."""

    value: float
    unit: str | None
    read_at: datetime
    source: str | None
    reading_source: str | None
    registers: list[dict[str, Any]] = field(default_factory=list)


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def meter_unit(fuel: str, consumption_units: str | None) -> str | None:
    """The Home Assistant unit for a meter's register, or None if unknown."""
    if fuel == "electricity":
        return UnitOfEnergy.KILO_WATT_HOUR
    return _GAS_UNITS.get((consumption_units or "").strip())


def parse_meters(data: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Active import meters per fuel, as {"id", "units"}."""
    meters: dict[str, list[dict[str, Any]]] = {"electricity": [], "gas": []}
    for prop in (data.get("account") or {}).get("properties") or []:
        for fuel, key in (("electricity", "electricityMeterPoints"), ("gas", "gasMeterPoints")):
            for point in prop.get(key) or []:
                if point.get("direction") == "EXPORT":
                    continue
                for meter in point.get("meters") or []:
                    if meter.get("id"):
                        meters[fuel].append(
                            {"id": str(meter["id"]), "units": meter.get("consumptionUnits")}
                        )
    return meters


def parse_latest_reading(
    fuel: str, data: dict[str, Any], unit: str | None
) -> MeterReading | None:
    """The newest reading with a numeric value on every register."""
    key = f"{fuel}MeterReadings"
    best: MeterReading | None = None
    for edge in (data.get(key) or {}).get("edges") or []:
        node = (edge or {}).get("node") or {}
        read_at = dt_util.parse_datetime(node.get("readAt") or "")
        registers = [
            {"name": r.get("name"), "value": _float(r.get("value"))}
            for r in node.get("registers") or []
        ]
        if not read_at or not registers or any(r["value"] is None for r in registers):
            continue
        if best is not None and read_at <= best.read_at:
            continue
        # Multi-rate meters (e.g. Economy 7) have one register per rate; the
        # state is their total, and each register is in the attributes
        best = MeterReading(
            value=round(sum(r["value"] for r in registers), 3),
            unit=unit,
            read_at=read_at,
            source=node.get("source"),
            reading_source=node.get("readingSource"),
            registers=registers,
        )
    return best


class EonNextMeterReadingCoordinator(DataUpdateCoordinator[dict[str, MeterReading | None]]):
    """Fetches the latest register reading for each fuel's meter."""

    def __init__(self, hass: HomeAssistant, ev: EonNextEVCoordinator) -> None:
        """Initialise the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_meter_readings",
            update_interval=timedelta(minutes=METER_READING_SCAN_INTERVAL),
        )
        self._ev = ev
        self.account_number = ev.account_number

    async def _async_update_data(self) -> dict[str, MeterReading | None]:
        """Find the meters, then the newest reading across each fuel's meters."""
        account = {"accountNumber": self.account_number}
        meters = parse_meters(await self._ev.async_graphql_query(QUERY_METERS, account))
        latest: dict[str, MeterReading | None] = {}
        for fuel, fuel_meters in meters.items():
            latest[fuel] = None
            for meter in fuel_meters:
                data = await self._ev.async_graphql_query(
                    QUERY_READINGS[fuel], {**account, "meterId": meter["id"]}
                )
                reading = parse_latest_reading(fuel, data, meter_unit(fuel, meter["units"]))
                current = latest[fuel]
                if reading and (current is None or reading.read_at > current.read_at):
                    latest[fuel] = reading
        return latest
