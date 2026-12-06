"""Tests for the config, reauth, reconfigure and options flows in config_flow.py.

The two auth calls are patched where config_flow imports them, so each step runs
against scripted answers and no request leaves the test.
"""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest
from homeassistant import config_entries
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.eon_next_home.auth import InvalidAuthError
from custom_components.eon_next_home.const import (
    CONF_ACCOUNT_NUMBER,
    CONF_DEVICE_ID,
    CONF_SCAN_INTERVAL,
    CONF_TOKEN,
    CONF_TOKEN_EXPIRY,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
)

ACCOUNT = "A-1234ABCD"
OTHER_ACCOUNT = "A-5678EFGH"
API_KEY = "sk_live_test"
TOKEN = "new-token"
EXPIRY = 1_900_000_000

FLOW = "custom_components.eon_next_home.config_flow"


@pytest.fixture(autouse=True)
def _custom(recorder_mock, enable_custom_integrations: None) -> None:
    """Start the recorder (a manifest dependency) and allow custom integrations."""


@pytest.fixture
def mock_setup_entry() -> Generator[AsyncMock]:
    """Stop a created or reloaded entry from really setting up."""
    with patch(
        "custom_components.eon_next_home.async_setup_entry", return_value=True
    ) as mock:
        yield mock


@pytest.fixture
def mock_token() -> Generator[AsyncMock]:
    """The API key exchange; succeeds unless a test sets a side effect."""
    with patch(f"{FLOW}.async_obtain_token", return_value=(TOKEN, EXPIRY)) as mock:
        yield mock


@pytest.fixture
def mock_accounts() -> Generator[AsyncMock]:
    """The account lookup; one account unless a test changes it."""
    with patch(f"{FLOW}.async_get_account_numbers", return_value=[ACCOUNT]) as mock:
        yield mock


def _entry(hass: HomeAssistant, **data: object) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ACCOUNT,
        title=f"E.ON Next Home ({ACCOUNT})",
        data={
            CONF_API_KEY: API_KEY,
            CONF_TOKEN: "old-token",
            CONF_TOKEN_EXPIRY: 1,
            CONF_ACCOUNT_NUMBER: ACCOUNT,
            **data,
        },
    )
    entry.add_to_hass(hass)
    return entry


EXPECTED_DATA = {
    CONF_API_KEY: API_KEY,
    CONF_TOKEN: TOKEN,
    CONF_TOKEN_EXPIRY: EXPIRY,
    CONF_ACCOUNT_NUMBER: ACCOUNT,
}


# ── User step ──────────────────────────────────────────────────────────────────


async def test_user_single_account_creates_entry(
    hass: HomeAssistant, mock_setup_entry, mock_token, mock_accounts
) -> None:
    """One account: the key is checked, trimmed, and the entry made straight away."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: f"  {API_KEY}\n"}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == f"E.ON Next Home ({ACCOUNT})"
    assert result["data"] == EXPECTED_DATA
    assert result["result"].unique_id == ACCOUNT
    mock_token.assert_awaited_once()
    assert mock_token.await_args.args[1] == API_KEY
    assert mock_accounts.await_args.args[1] == TOKEN
    assert len(mock_setup_entry.mock_calls) == 1


async def test_user_several_accounts_asks_which(
    hass: HomeAssistant, mock_setup_entry, mock_token, mock_accounts
) -> None:
    """Several accounts: a dropdown step, defaulting to the first, picks one."""
    mock_accounts.return_value = [ACCOUNT, OTHER_ACCOUNT]
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "account"
    schema = result["data_schema"].schema
    key = next(k for k in schema if k == CONF_ACCOUNT_NUMBER)
    assert key.default() == ACCOUNT
    assert schema[key].config["options"] == [ACCOUNT, OTHER_ACCOUNT]

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCOUNT_NUMBER: OTHER_ACCOUNT}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == f"E.ON Next Home ({OTHER_ACCOUNT})"
    assert result["data"] == {**EXPECTED_DATA, CONF_ACCOUNT_NUMBER: OTHER_ACCOUNT}
    assert result["result"].unique_id == OTHER_ACCOUNT


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (aiohttp.ClientConnectionError(), "cannot_connect"),
        (InvalidAuthError("rejected"), "invalid_auth"),
        (ValueError("boom"), "unknown"),
    ],
)
@pytest.mark.usefixtures("mock_setup_entry")
async def test_user_errors_then_recovers(
    hass: HomeAssistant,
    mock_token,
    mock_accounts,
    error: Exception,
    reason: str,
) -> None:
    """A failed check shows the error on the same form, and a retry can succeed."""
    mock_token.side_effect = error
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": reason}

    mock_token.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == EXPECTED_DATA


async def test_user_account_lookup_failure(
    hass: HomeAssistant, mock_token, mock_accounts
) -> None:
    """A failure listing accounts is reported like a failed key check."""
    mock_accounts.side_effect = InvalidAuthError("no accounts")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


async def test_user_already_configured(
    hass: HomeAssistant, mock_token, mock_accounts
) -> None:
    """The same account can't be added twice."""
    _entry(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


# ── Reauth ─────────────────────────────────────────────────────────────────────


async def test_reauth_replaces_credentials(
    hass: HomeAssistant, mock_setup_entry, mock_token, mock_accounts
) -> None:
    """Reauth swaps in the new key and token, keeps the device, drops old keys."""
    entry = _entry(hass, **{CONF_DEVICE_ID: "dev-1", "username": "old@example.com"})
    result = await entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["errors"] == {}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: f" {API_KEY} "}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert dict(entry.data) == {**EXPECTED_DATA, CONF_DEVICE_ID: "dev-1"}


async def test_reauth_without_device(
    hass: HomeAssistant, mock_setup_entry, mock_token, mock_accounts
) -> None:
    """No cached device: none is added."""
    entry = _entry(hass)
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["reason"] == "reauth_successful"
    assert dict(entry.data) == EXPECTED_DATA


async def test_reauth_wrong_account(
    hass: HomeAssistant, mock_token, mock_accounts
) -> None:
    """A key for a login that can't see this entry's account is refused."""
    entry = _entry(hass)
    mock_accounts.return_value = [OTHER_ACCOUNT]
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert entry.data[CONF_TOKEN] == "old-token"


async def test_reauth_error_shows_form(
    hass: HomeAssistant, mock_token, mock_accounts
) -> None:
    """A rejected key keeps the reauth form open with the error."""
    entry = _entry(hass)
    mock_token.side_effect = InvalidAuthError("rejected")
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["errors"] == {"base": "invalid_auth"}


# ── Reconfigure ────────────────────────────────────────────────────────────────


async def test_reconfigure_switches_account(
    hass: HomeAssistant, mock_setup_entry, mock_token, mock_accounts
) -> None:
    """Reconfigure lists the login's accounts and moves the entry to the chosen one."""
    entry = _entry(hass, **{CONF_DEVICE_ID: "dev-1"})
    mock_accounts.return_value = [ACCOUNT, OTHER_ACCOUNT]
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert mock_token.await_args.args[1] == API_KEY
    schema = result["data_schema"].schema
    key = next(k for k in schema if k == CONF_ACCOUNT_NUMBER)
    assert key.default() == ACCOUNT

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCOUNT_NUMBER: OTHER_ACCOUNT}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.unique_id == OTHER_ACCOUNT
    assert entry.title == f"E.ON Next Home ({OTHER_ACCOUNT})"
    assert entry.data[CONF_ACCOUNT_NUMBER] == OTHER_ACCOUNT
    assert entry.data[CONF_TOKEN] == "old-token"
    assert CONF_DEVICE_ID not in entry.data


async def test_reconfigure_to_configured_account(
    hass: HomeAssistant, mock_token, mock_accounts
) -> None:
    """Moving onto an account that already has an entry is refused."""
    entry = _entry(hass)
    MockConfigEntry(domain=DOMAIN, unique_id=OTHER_ACCOUNT).add_to_hass(hass)
    mock_accounts.return_value = [ACCOUNT, OTHER_ACCOUNT]
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCOUNT_NUMBER: OTHER_ACCOUNT}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.unique_id == ACCOUNT


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (aiohttp.ClientConnectionError(), "cannot_connect"),
        (InvalidAuthError("rejected"), "invalid_auth"),
        (ValueError("boom"), "unknown"),
    ],
)
async def test_reconfigure_auth_failure_aborts(
    hass: HomeAssistant,
    mock_token,
    mock_accounts,
    error: Exception,
    reason: str,
) -> None:
    """If the saved key no longer works, reconfigure stops with the reason."""
    entry = _entry(hass)
    mock_token.side_effect = error
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason


async def test_reconfigure_entry_without_api_key(
    hass: HomeAssistant, mock_token, mock_accounts
) -> None:
    """An entry from before API keys sends an empty key, which E.ON rejects."""
    entry = _entry(hass)
    hass.config_entries.async_update_entry(
        entry, data={k: v for k, v in entry.data.items() if k != CONF_API_KEY}
    )
    mock_token.side_effect = InvalidAuthError("rejected")
    result = await entry.start_reconfigure_flow(hass)
    assert result["reason"] == "invalid_auth"
    assert mock_token.await_args.args[1] == ""


# ── Options ────────────────────────────────────────────────────────────────────


async def test_options_flow_default_and_save(
    hass: HomeAssistant, mock_setup_entry
) -> None:
    """The form defaults to 15 minutes and saves the new interval."""
    entry = _entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
    key = next(k for k in result["data_schema"].schema if k == CONF_SCAN_INTERVAL)
    assert key.default() == DEFAULT_SCAN_INTERVAL

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SCAN_INTERVAL: 30}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_SCAN_INTERVAL] == 30


async def test_options_flow_shows_saved_interval(hass: HomeAssistant) -> None:
    """A saved interval is the form's default next time."""
    entry = _entry(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_SCAN_INTERVAL: 45})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    key = next(k for k in result["data_schema"].schema if k == CONF_SCAN_INTERVAL)
    assert key.default() == 45


async def test_options_flow_rejects_too_short(hass: HomeAssistant) -> None:
    """Intervals below the floor are refused, so E.ON isn't polled too hard."""
    entry = _entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {CONF_SCAN_INTERVAL: MIN_SCAN_INTERVAL - 1}
        )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SCAN_INTERVAL: MIN_SCAN_INTERVAL}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_SCAN_INTERVAL] == MIN_SCAN_INTERVAL
