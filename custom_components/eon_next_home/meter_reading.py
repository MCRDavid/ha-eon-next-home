"""Meter register readings: what the electricity and gas meters show.

E.ON Next only stores billing reads in its readings history (opening,
closing, periodic and customer-submitted reads), so a new one may not appear
for months. The smart meter's daily register reads are offered through
supplyPoint.readings (ACCUMULATION), but on E.ON Next most of those values
come back exactly doubled, so they can't be trusted.

Instead the reading is worked out as the latest billing read plus the
consumption the smart meter has reported since, in the meter's own units:
kWh for electricity and m³ for gas. It reconciles exactly with the billing
reads and is as up to date as the consumption data (usually 1-2 days behind).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    METER_READING_SCAN_INTERVAL,
    QUERY_METER_READINGS,
    QUERY_METERS,
    QUERY_SUPPLY_POINT_USAGE,
    SUPPLY_POINT_MARKETS,
    SUPPLY_POINT_READINGS_PAGE_SIZE,
    SUPPLY_POINT_UNITS,
)
from .coordinator import RATE_LIMIT_ERROR, EonNextEVCoordinator, RidesOutBlips
from .energy import FUELS, EonNextTariffCoordinator

_LOGGER = logging.getLogger(__name__)

# Meter point field holding the identifier supplyPoint is looked up by
_SUPPLY_POINT_FIELDS = {"electricity": "mpan", "gas": "mprn"}


@dataclass(frozen=True)
class MeterRegister:
    """What one fuel's meter reads, worked out from the latest billing read."""

    fuel: str
    unit: str  # "kWh" or "m³"
    value: float
    read_value: float  # the latest billing read
    read_at: datetime
    read_source: str | None
    usage_since_read: float
    usage_up_to: datetime | None  # end of the latest consumption counted


@dataclass(frozen=True)
class _Meter:
    fuel: str
    meter_id: str
    supply_point: str  # MPAN or MPRN; never logged
    unit: str  # "kWh" or "m³"


def _decimal(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def meter_unit(fuel: str, consumption_units: str | None) -> str | None:
    """The meter's unit, or None if it isn't one the sensor supports.

    Electricity is always kWh. Gas is usually m³; older imperial gas meters
    (ft³ or hundreds of ft³) aren't supported because the consumption data's
    units for them are unknown.
    """
    if fuel == "electricity":
        return "kWh"
    unit = (consumption_units or "").strip().replace("m3", "m³")
    return unit if unit == "m³" else None


def parse_meters(data: dict[str, Any]) -> dict[str, _Meter]:
    """Pick the first active import meter for each fuel across the account."""
    meters: dict[str, _Meter] = {}
    for prop in (data.get("account") or {}).get("properties") or []:
        for fuel in FUELS:
            field = _SUPPLY_POINT_FIELDS[fuel]
            for point in prop.get(f"{fuel}MeterPoints") or []:
                if (
                    fuel in meters
                    or point.get("direction") == "EXPORT"
                    or not point.get(field)
                ):
                    continue
                for meter in point.get("meters") or []:
                    unit = meter_unit(fuel, meter.get("consumptionUnits"))
                    if meter.get("id") and unit:
                        meters[fuel] = _Meter(
                            fuel, str(meter["id"]), point[field], unit
                        )
                        break
    return meters


def parse_billing_read(
    connection: dict[str, Any],
) -> tuple[Decimal, datetime, str | None] | None:
    """Return (value, read at, source) of the newest usable single-register read.

    Reads E.ON Next has quarantined (for example a disputed customer read)
    are skipped, as the website's readings history does.
    """
    for edge in connection.get("edges") or []:
        node = (edge or {}).get("node") or {}
        read_at = dt_util.parse_datetime(
            node.get("readAt")
            or ""  # pragma: no mutate: parse_datetime("") and ("XXXX") are both None
        )
        registers = node.get("registers") or []
        if len(registers) > 1:
            # Day/night meters have a register per rate, and the consumption
            # data doesn't say which register it went on
            return None
        if read_at is None or not registers or registers[0].get("isQuarantined"):
            continue
        value = _decimal(registers[0].get("value"))
        if value is not None:
            return value, dt_util.as_utc(read_at), node.get("source")
    return None


class EonNextMeterReadingCoordinator(
    RidesOutBlips, DataUpdateCoordinator[dict[str, MeterRegister]]
):
    """Works out each fuel's current meter reading.

    Keeps the last readings through a rate limit (see RidesOutBlips).
    """

    def __init__(
        self,
        hass: HomeAssistant,
        ev: EonNextEVCoordinator,
        tariffs: EonNextTariffCoordinator,
    ) -> None:
        """Initialise the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_meter_readings",
            update_interval=timedelta(minutes=METER_READING_SCAN_INTERVAL),
        )
        self._ev = ev
        self._tariffs = tariffs
        self.account_number = ev.account_number

    def meter_device_info(self, fuel: str) -> DeviceInfo:
        """A fuel's meter reading belongs on that fuel's meter device."""
        return self._tariffs.meter_device_info(fuel)

    async def _async_update_data(self) -> dict[str, MeterRegister]:
        """Fetch the latest billing read and the usage since, per fuel."""
        try:
            meters = parse_meters(
                await self._ev.async_graphql_query(
                    QUERY_METERS, {"accountNumber": self.account_number}
                )
            )
            registers: dict[str, MeterRegister] = {}
            for fuel, meter in meters.items():
                if register := await self._async_register(meter):
                    registers[fuel] = register
        except UpdateFailed as err:
            return self._ride_out(
                err, (RATE_LIMIT_ERROR,), timedelta(minutes=METER_READING_SCAN_INTERVAL)
            )
        self._note_good_poll()
        return registers

    async def _async_register(self, meter: _Meter) -> MeterRegister | None:
        data = await self._ev.async_graphql_query(
            QUERY_METER_READINGS[meter.fuel],
            {"accountNumber": self.account_number, "meterId": meter.meter_id},
        )
        billing = parse_billing_read(data.get(f"{meter.fuel}MeterReadings") or {})
        if billing is None:
            _LOGGER.debug("No usable %s billing read for a meter reading", meter.fuel)
            return None
        read_value, read_at, source = billing

        since = await self._async_usage_since(meter, read_at)
        if since is None:
            return None
        usage, up_to = since
        return MeterRegister(
            fuel=meter.fuel,
            unit=meter.unit,
            value=float(round(read_value + usage, 3)),
            read_value=float(read_value),
            read_at=read_at,
            read_source=source,
            usage_since_read=float(round(usage, 3)),
            usage_up_to=up_to,
        )

    async def _async_usage_since(
        self, meter: _Meter, since: datetime
    ) -> tuple[Decimal, datetime | None] | None:
        """Sum the daily consumption from `since` to now, following pages.

        Returns None if the usage isn't in the meter's unit.
        """
        total = Decimal(0)
        up_to: datetime | None = None
        after: str | None = None
        now = dt_util.utcnow()
        if since >= now:
            return total, None
        while True:
            data = await self._ev.async_graphql_query(
                QUERY_SUPPLY_POINT_USAGE,
                {
                    "identifier": meter.supply_point,
                    "marketName": SUPPLY_POINT_MARKETS[meter.fuel],
                    "startAt": since.isoformat(),
                    "endAt": now.isoformat(),
                    "first": SUPPLY_POINT_READINGS_PAGE_SIZE,
                    "after": after,
                },
            )
            readings = ((data.get("supplyPoint") or {}).get("readings") or {}).get(
                "importReadings"
            ) or {}
            for edge in readings.get("edges") or []:
                node = edge.get("node") or {}
                value = _decimal(node.get("value"))
                end = dt_util.parse_datetime(
                    node.get("intervalEnd")
                    or ""  # pragma: no mutate: parse_datetime("") and ("XXXX") are both None
                )
                if value is None or end is None:
                    continue
                if node.get("units") != SUPPLY_POINT_UNITS[meter.unit]:
                    # Adding usage in another unit to the read would be wrong
                    _LOGGER.warning(
                        "E.ON Next returned %s usage in %s, not %s; "
                        "the meter reading can't be worked out",
                        meter.fuel,
                        node.get("units"),
                        meter.unit,
                    )
                    return None
                total += value
                end = dt_util.as_utc(end)
                up_to = end if up_to is None else max(up_to, end)
            page = readings.get("pageInfo") or {}
            if not page.get("hasNextPage") or not page.get("endCursor"):
                return total, up_to
            after = page["endCursor"]
