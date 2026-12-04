"""Tests for confirmed preference writes and the preferences_changed event.

E.ON can accept a change to the target charge or ready-by time and still not
keep it (it has reset a car to its own defaults of 80% by 08:00 minutes after a
write). So every write is read back, a change made outside Home Assistant is
reported as an event, and a value that isn't being changed is sent back as E.ON
holds it now rather than from a poll that may be stale.
"""
from __future__ import annotations

import logging
from datetime import time as dt_time
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

import pytest
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import async_capture_events

from custom_components.eon_next_home import coordinator as coord_mod
from custom_components.eon_next_home.const import (
    EVENT_PREFERENCES_CHANGED,
    MUTATION_SET_DEVICE_PREFS,
    QUERY_DEVICE_PREFERENCES,
)
from custom_components.eon_next_home.coordinator import (
    CONFIRM_RETRY_DELAY,
    describe_preferences,
    normalise_schedules,
)
from custom_components.eon_next_home.number import EonNextEVSocNumber
from custom_components.eon_next_home.time import EonNextEVReadyByTime

from test_auth_and_coordinator import ACCOUNT, _ev, make_coord  # noqa: F401

DAYS = ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")
SLEEP = "custom_components.eon_next_home.coordinator.asyncio.sleep"


def _week(time="04:00:00", soc=100.0):
    """Seven identical days, in E.ON's own format ("HH:MM:SS", float %)."""
    return [{"dayOfWeek": d, "time": time, "max": soc} for d in DAYS]


def _held(schedules, dev_id="DEV1"):
    """A GetDevicePreferences answer."""
    return {"devices": [{"id": dev_id, "name": "My EV", "deviceType": "ELECTRIC_VEHICLES", "preferences": {"schedules": schedules}}]}


def _coord_with(make_coord, schedules, dev_id="DEV1"):
    coord = make_coord()
    coord.data = coord_mod._with_legacy_keys({"devices": [_ev(dev_id, schedules=schedules)]})
    return coord


def _sent(mutate):
    """(time, max) pairs of every write, in order."""
    out = []
    for c in mutate.await_args_list:
        assert c.args[0] == MUTATION_SET_DEVICE_PREFS
        schedules = c.args[1]["input"]["schedules"]
        assert [s["dayOfWeek"] for s in schedules] == list(DAYS)
        pairs = {(s["time"], s["max"]) for s in schedules}
        assert len(pairs) == 1
        out.append(pairs.pop())
    return out


# ── Comparing schedules ────────────────────────────────────────────────────────


def test_normalise_matches_what_was_sent_with_what_eon_answers() -> None:
    sent = [{"dayOfWeek": d, "time": "04:00", "max": 100} for d in reversed(DAYS)]
    assert normalise_schedules(sent) == normalise_schedules(_week("04:00:00", 100.0))
    assert normalise_schedules(_week())[0] == ("MONDAY", "04:00", 100)
    assert normalise_schedules(_week()) != normalise_schedules(_week("04:00:00", 95.0))


def test_normalise_drops_rows_it_cannot_place() -> None:
    rows = [None, {}, {"dayOfWeek": "FUNDAY", "time": "01:00", "max": 1}, {"dayOfWeek": "SUNDAY", "time": None, "max": None}]
    assert normalise_schedules(rows) == (("SUNDAY", None, None),)
    assert normalise_schedules(None) == ()


def test_describe_preferences() -> None:
    assert describe_preferences(_week("08:00:00", 80.0)) == {"target_charge": 80, "ready_by": "08:00", "same_every_day": True}
    weekend_differs = _week()[:5] + _week("09:00:00", 60.0)[5:]
    assert describe_preferences(weekend_differs) == {"target_charge": 100, "ready_by": "04:00", "same_every_day": False}
    # Six days can't be "the same every day"
    assert describe_preferences(_week()[:6])["same_every_day"] is False
    assert describe_preferences([]) == {"target_charge": None, "ready_by": None, "same_every_day": False}
    # Monday is the one shown, as on the entities
    monday_differs = _week("05:00:00", 90.0)[:1] + _week()[1:]
    assert describe_preferences(list(reversed(monday_differs)))["target_charge"] == 90


@pytest.mark.parametrize(
    "prefs, text",
    [
        ({"target_charge": 80, "ready_by": "08:00", "same_every_day": True}, "80% by 08:00"),
        ({"target_charge": 80, "ready_by": "08:00", "same_every_day": False}, "80% by 08:00 (not the same every day)"),
        ({"target_charge": 80, "ready_by": None, "same_every_day": False}, "80% by an unknown time (not the same every day)"),
        ({"target_charge": None, "ready_by": "08:00", "same_every_day": False}, "an unknown charge by 08:00 (not the same every day)"),
        ({"target_charge": None, "ready_by": None, "same_every_day": False}, "no charging preferences"),
    ],
)
def test_describe_for_humans(prefs, text) -> None:
    assert coord_mod._describe_for_humans(prefs) == text


# ── Confirmed writes ───────────────────────────────────────────────────────────


async def test_a_write_is_read_back_shown_and_announced(hass, make_coord) -> None:
    coord = _coord_with(make_coord, _week("08:00:00", 80.0))
    events = async_capture_events(hass, EVENT_PREFERENCES_CHANGED)
    query = AsyncMock(return_value=_held(_week("04:00:00", 100.0)))
    with patch.object(coord, "async_graphql_mutation", AsyncMock()) as mutate, patch.object(
        coord, "async_graphql_query", query
    ), patch(SLEEP, AsyncMock()) as sleep:
        held = await coord.async_set_charge_preferences(100, "04:00:30")

    assert _sent(mutate) == [("04:00", 100)]
    # Both values given, so the only read is the read-back
    query.assert_awaited_once_with(QUERY_DEVICE_PREFERENCES, {"accountNumber": ACCOUNT})
    sleep.assert_not_awaited()
    assert held == {"target_charge": 100, "ready_by": "04:00", "same_every_day": True}
    # The entities show the confirmed values straight away, not after the next poll
    assert coord.data["vehicleChargingPreferences"]["weekdayTargetSoc"] == 100
    assert coord.data["vehicleChargingPreferences"]["weekdayTargetTime"] == "04:00"
    await hass.async_block_till_done()
    assert [e.data for e in events] == [
        {
            "config_entry_id": coord._entry.entry_id,
            "device_id": "DEV1",
            "vehicle": "My EV",
            "changed_by": "home_assistant",
            "target_charge": 100,
            "ready_by": "04:00",
            "same_every_day": True,
            "previous_target_charge": 80,
            "previous_ready_by": "08:00",
        }
    ]


async def test_a_value_left_out_comes_from_eon_now_not_the_last_poll(make_coord) -> None:
    # The last poll says 80% by 08:00, but E.ON already holds 100% by 04:00
    # (e.g. another automation changed it a moment ago). Setting only the time
    # must not send the stale 80% back.
    coord = _coord_with(make_coord, _week("08:00:00", 80.0))
    query = AsyncMock(side_effect=[_held(_week("04:00:00", 100.0)), _held(_week("06:15:00", 100.0))])
    with patch.object(coord, "async_graphql_mutation", AsyncMock()) as mutate, patch.object(
        coord, "async_graphql_query", query
    ):
        held = await coord.async_set_charge_preferences(ready_by="06:15")
    assert _sent(mutate) == [("06:15", 100)]
    # Read before the write, and back after it, the same way
    assert query.await_args_list == [call(QUERY_DEVICE_PREFERENCES, {"accountNumber": ACCOUNT})] * 2
    assert held["ready_by"] == "06:15"


async def test_setting_only_the_target_keeps_eons_ready_time(make_coord) -> None:
    coord = _coord_with(make_coord, _week("08:00:00", 80.0))
    query = AsyncMock(side_effect=[_held(_week("04:00:00", 100.0)), _held(_week("04:00:00", 90.0))])
    with patch.object(coord, "async_graphql_mutation", AsyncMock()) as mutate, patch.object(
        coord, "async_graphql_query", query
    ):
        await coord.async_set_charge_preferences(target_soc=90)
    assert _sent(mutate) == [("04:00", 90)]


async def test_defaults_fill_in_when_eon_holds_no_preferences(make_coord) -> None:
    coord = _coord_with(make_coord, None)
    query = AsyncMock(side_effect=[_held(None), _held(_week("07:00:00", 80.0))])
    with patch.object(coord, "async_graphql_mutation", AsyncMock()) as mutate, patch.object(
        coord, "async_graphql_query", query
    ):
        await coord.async_set_charge_preferences(ready_by="07:00")
    assert _sent(mutate) == [("07:00", 80)]

    query = AsyncMock(side_effect=[{"devices": []}, _held(_week("07:00:00", 50.0))])
    with patch.object(coord, "async_graphql_mutation", AsyncMock()) as mutate, patch.object(
        coord, "async_graphql_query", query
    ):
        await coord.async_set_charge_preferences(target_soc=50)
    assert _sent(mutate) == [("07:00", 50)]


async def test_nothing_to_set_is_an_error(make_coord) -> None:
    coord = _coord_with(make_coord, _week())
    with patch.object(coord, "async_graphql_mutation", AsyncMock()) as mutate, patch.object(
        coord, "async_graphql_query", AsyncMock()
    ) as query:
        with pytest.raises(HomeAssistantError, match="^Give a target charge, a ready-by time or both$"):
            await coord.async_set_charge_preferences()
    mutate.assert_not_awaited()
    query.assert_not_awaited()


async def test_a_write_eon_did_not_keep_is_an_error(hass, make_coord) -> None:
    coord = _coord_with(make_coord, _week("04:00:00", 100.0))
    coord._last_written = "earlier"
    events = async_capture_events(hass, EVENT_PREFERENCES_CHANGED)
    reset = _held(_week("08:00:00", 80.0))
    query = AsyncMock(side_effect=[reset, reset])
    with patch.object(coord, "async_graphql_mutation", AsyncMock()), patch.object(
        coord, "async_graphql_query", query
    ), patch(SLEEP, AsyncMock()) as sleep:
        with pytest.raises(
            HomeAssistantError,
            match=r"^E\.ON Next accepted 100% by 04:00 but still shows 80% by 08:00$",
        ):
            await coord.async_set_charge_preferences(100, "04:00:59")
    # Looked twice, with one pause between
    assert query.await_count == 2
    sleep.assert_awaited_once_with(CONFIRM_RETRY_DELAY)
    assert CONFIRM_RETRY_DELAY == 3
    # The entities show what E.ON really holds, and nothing is announced
    assert coord.data["vehicleChargingPreferences"]["weekdayTargetSoc"] == 80
    assert coord._last_written == "earlier"
    await hass.async_block_till_done()
    assert events == []


async def test_the_error_says_when_eon_shows_different_days(make_coord) -> None:
    coord = _coord_with(make_coord, _week())
    mixed = _held(_week()[:5] + _week("09:00:00", 60.0)[5:])
    with patch.object(coord, "async_graphql_mutation", AsyncMock()), patch.object(
        coord, "async_graphql_query", AsyncMock(return_value=mixed)
    ), patch(SLEEP, AsyncMock()):
        with pytest.raises(HomeAssistantError, match=r"shows 100% by 04:00 \(not the same every day\)$"):
            await coord.async_set_charge_preferences(90, "04:00")
    with patch.object(coord, "async_graphql_mutation", AsyncMock()), patch.object(
        coord, "async_graphql_query", AsyncMock(return_value=_held([]))
    ), patch(SLEEP, AsyncMock()):
        with pytest.raises(HomeAssistantError, match="shows no charging preferences$"):
            await coord.async_set_charge_preferences(90, "04:00")


async def test_a_slow_eon_is_given_a_second_look(make_coord) -> None:
    coord = _coord_with(make_coord, _week("08:00:00", 80.0))
    query = AsyncMock(side_effect=[_held(_week("08:00:00", 80.0)), _held(_week("04:00:00", 100.0))])
    with patch.object(coord, "async_graphql_mutation", AsyncMock()), patch.object(
        coord, "async_graphql_query", query
    ), patch(SLEEP, AsyncMock()) as sleep:
        held = await coord.async_set_charge_preferences(100, "04:00")
    sleep.assert_awaited_once_with(CONFIRM_RETRY_DELAY)
    assert held["target_charge"] == 100
    assert coord._last_written == normalise_schedules(_week())


async def test_no_event_when_nothing_changed_or_when_asked_not_to(hass, make_coord) -> None:
    coord = _coord_with(make_coord, _week())
    events = async_capture_events(hass, EVENT_PREFERENCES_CHANGED)
    with patch.object(coord, "async_graphql_mutation", AsyncMock()), patch.object(
        coord, "async_graphql_query", AsyncMock(return_value=_held(_week()))
    ):
        await coord.async_set_charge_preferences(100, "04:00")
    with patch.object(coord, "async_graphql_mutation", AsyncMock()), patch.object(
        coord, "async_graphql_query", AsyncMock(return_value=_held(_week("05:00:00")))
    ):
        await coord.async_set_charge_preferences(100, "05:00", announce=False)
    await hass.async_block_till_done()
    assert events == []
    assert coord.data["vehicleChargingPreferences"]["weekdayTargetTime"] == "05:00"


async def test_a_read_back_for_another_car_is_not_shown(make_coord) -> None:
    # E.ON switched to another car between the write and the read-back
    coord = _coord_with(make_coord, _week("08:00:00", 80.0))
    with patch.object(coord, "async_graphql_mutation", AsyncMock()), patch.object(
        coord, "async_graphql_query", AsyncMock(return_value=_held(_week(), dev_id="OTHER"))
    ):
        await coord.async_set_charge_preferences(100, "04:00")
    assert coord.data["vehicleChargingPreferences"]["weekdayTargetSoc"] == 80


async def test_a_write_before_any_data_still_confirms(make_coord) -> None:
    coord = make_coord()
    coord.data = None
    with patch.object(coord, "async_graphql_mutation", AsyncMock()), patch.object(
        coord, "async_graphql_query", AsyncMock(return_value=_held(_week()))
    ):
        held = await coord.async_set_charge_preferences(100, "04:00")
    assert held["target_charge"] == 100
    assert coord.data is None


async def test_show_schedules_keeps_other_devices_and_preference_fields(make_coord) -> None:
    coord = make_coord()
    other = {"id": "BATTERY", "deviceType": "BATTERIES"}
    ev = _ev(schedules=_week("08:00:00", 80.0))
    ev["preferences"]["mode"] = "CHARGE"
    coord.data = coord_mod._with_legacy_keys({"devices": [other, ev], "ocppConnection": {"isConnected": True}})
    coord._show_schedules("DEV1", _week())
    assert coord.data["devices"][0] == other
    assert coord.data["devices"][1]["preferences"] == {"mode": "CHARGE", "schedules": _week()}
    assert coord.data["ocppConnection"] == {"isConnected": True}
    assert coord.data["vehicleChargingPreferences"]["weekdayTargetSoc"] == 100


# ── Changes made outside Home Assistant ────────────────────────────────────────


async def test_a_poll_reports_eons_own_change(hass, make_coord, caplog) -> None:
    coord = _coord_with(make_coord, _week())
    events = async_capture_events(hass, EVENT_PREFERENCES_CHANGED)
    snapshot = {"devices": [_ev(schedules=_week("08:00:00", 80.0))], "flexPlannedDispatches": []}
    with caplog.at_level(logging.INFO), patch.object(
        coord, "async_graphql_query", AsyncMock(return_value=snapshot)
    ):
        data = await coord._async_update_data()
    assert data["vehicleChargingPreferences"]["weekdayTargetSoc"] == 80
    await hass.async_block_till_done()
    assert [e.data for e in events] == [
        {
            "config_entry_id": coord._entry.entry_id,
            "device_id": "DEV1",
            "vehicle": "My EV",
            "changed_by": "outside_home_assistant",
            "target_charge": 80,
            "ready_by": "08:00",
            "same_every_day": True,
            "previous_target_charge": 100,
            "previous_ready_by": "04:00",
        }
    ]
    assert [r.getMessage() for r in caplog.records if r.name == coord_mod.__name__] == [
        "E.ON Next's charging preferences were changed outside Home Assistant: "
        "100% by 04:00 -> 80% by 08:00"
    ]


@pytest.mark.parametrize(
    "before, after, last_written",
    [
        # First poll after start-up: nothing to compare with
        (None, _ev(schedules=_week("08:00:00")), None),
        # Unchanged
        (_ev(schedules=_week()), _ev(schedules=_week("04:00:00", 100)), None),
        # E.ON switched to another car: its preferences are its own
        (_ev(schedules=_week()), _ev("DEV2", schedules=_week("08:00:00", 80.0)), None),
        # E.ON stopped reporting preferences
        (_ev(schedules=_week()), _ev(schedules=None), None),
        # The poll saw this integration's own write before its read-back landed
        (_ev(schedules=_week("08:00:00", 80.0)), _ev(schedules=_week()), normalise_schedules(_week())),
        # No car at all
        (_ev(schedules=_week()), None, None),
    ],
)
async def test_no_outside_change_is_reported(hass, make_coord, before, after, last_written) -> None:
    coord = make_coord()
    coord.data = coord_mod._with_legacy_keys({"devices": [before]}) if before else None
    coord._last_written = last_written
    events = async_capture_events(hass, EVENT_PREFERENCES_CHANGED)
    coord._note_outside_change(coord.data, {"devices": [after] if after else []})
    await hass.async_block_till_done()
    assert events == []


# ── Entities ───────────────────────────────────────────────────────────────────


def _entity_coordinator():
    return SimpleNamespace(
        data={},
        account_number="A-1",
        device_info={},
        async_set_charge_preferences=AsyncMock(),
        async_request_refresh=AsyncMock(),
        async_add_listener=lambda *a, **k: (lambda: None),
    )


async def test_target_charge_entity_sets_only_the_target() -> None:
    coordinator = _entity_coordinator()
    await EonNextEVSocNumber(coordinator).async_set_native_value(85.0)
    coordinator.async_set_charge_preferences.assert_awaited_once_with(target_soc=85)
    coordinator.async_request_refresh.assert_awaited_once()


async def test_ready_by_entity_sets_only_the_time() -> None:
    coordinator = _entity_coordinator()
    await EonNextEVReadyByTime(coordinator).async_set_value(dt_time(6, 15, 59))
    coordinator.async_set_charge_preferences.assert_awaited_once_with(ready_by="06:15")
    coordinator.async_request_refresh.assert_awaited_once()
