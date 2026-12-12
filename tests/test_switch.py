"""Tests for the Boost Charge switch state."""

from __future__ import annotations

from types import SimpleNamespace

from custom_components.eon_next_home.switch import EonNextEVBoostChargeSwitch


def _switch(dispatches: list[dict]) -> EonNextEVBoostChargeSwitch:
    coordinator = SimpleNamespace(
        account_number="A-1234",
        device_info=None,
        data={"plannedDispatches": dispatches},
    )
    return EonNextEVBoostChargeSwitch(coordinator)  # type: ignore[arg-type]


def test_is_on_when_a_boost_dispatch_is_planned() -> None:
    assert _switch([{"meta": {"source": "bump-charge"}}]).is_on is True


def test_is_off_when_dispatch_source_is_null() -> None:
    """A dispatch whose meta.source is None counts as not boost, rather than raising."""
    assert _switch([{"meta": {"source": None}}]).is_on is False
