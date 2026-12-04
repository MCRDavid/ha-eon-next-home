"""DataUpdateCoordinator for E.ON Next EV Smart Charging."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .auth import (
    InvalidAuthError,
    async_check_response,
    async_obtain_token,
    async_post,
    create_session,
    is_edge_block,
)
from .const import (
    CONF_ACCOUNT_NUMBER,
    CONF_DEVICE_ID,
    CONF_SCAN_INTERVAL,
    CONF_TOKEN,
    CONF_TOKEN_EXPIRY,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MUTATION_SET_VEHICLE_PREFS,
    QUERY_ALL_DATA,
)

_LOGGER = logging.getLogger(__name__)

# After the CDN keeps refusing requests, stop polling for this long so a block
# can lapse instead of being fed
EDGE_BLOCK_BACKOFF = 3600  # seconds

# hass.data key holding {entry_id: time.monotonic() deadline}. The pause lives
# here, not on the coordinator, because a failed setup is retried with a new
# coordinator and would otherwise forget it and hit the CDN again at once.
_EDGE_BLOCK_KEY = f"{DOMAIN}_edge_block_until"


# Kraken's error code for an expired token
_TOKEN_EXPIRED_CODE = "KT-CT-1124"


def _describe_graphql_error(error: dict[str, Any]) -> str:
    """A GraphQL error's message plus Kraken's details, when it gives any.

    Kraken puts the useful part of a rejected mutation in extensions: a bare
    "Serializer validation error." says nothing on its own, while
    validationErrors names the field and the rule it broke.
    """
    message = error.get("message") or "unknown"
    extensions = error.get("extensions") or {}
    details: list[str] = []
    for item in extensions.get("validationErrors") or []:
        if not isinstance(item, dict) or not item.get("message"):
            continue
        path = item.get("inputPath") or item.get("path")
        where = ".".join(str(p) for p in path) if isinstance(path, list) and path else ""
        details.append(f"{where}: {item['message']}" if where else str(item["message"]))
    description = extensions.get("errorDescription")
    if description and description != message and description not in details:
        details.insert(0, str(description))
    return f"{message} ({'; '.join(details)})" if details else message


def _is_token_expiry(error: dict[str, Any], *, strict: bool) -> bool:
    """Whether a GraphQL error says the token has expired.

    Queries retry on any "expired" message, as before: a needless retry costs
    one request. A mutation is only sent again when the error is clearly about
    the token, so an unrelated "...expired" error can't apply a change twice.
    """
    message = (error.get("message") or "").lower()
    if "expired" not in message:
        return False
    if not strict:
        return True
    code = (error.get("extensions") or {}).get("errorCode")
    return code == _TOKEN_EXPIRED_CODE or "jwt" in message or "token" in message


class EonNextEVCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator that owns the API session and keeps tokens fresh."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialise the coordinator."""
        scan_minutes = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(minutes=scan_minutes),
        )
        self._entry = entry
        self._session = create_session()

        self.account_number: str = entry.data[CONF_ACCOUNT_NUMBER]
        self.device_id: str | None = entry.data.get(CONF_DEVICE_ID)

        # Entries created before the API-key switch have no key; the first
        # token fetch raises ConfigEntryAuthFailed so HA prompts for one.
        self._api_key: str | None = entry.data.get(CONF_API_KEY)
        self._token: str = entry.data.get(CONF_TOKEN, "")
        self._token_expiry: int = entry.data.get(CONF_TOKEN_EXPIRY, 0)  # Unix timestamp
        # The energy coordinators share this token, so refreshes must not race
        self._token_lock = asyncio.Lock()

    # ── Session and CDN-block pause ────────────────────────────────────────────

    @property
    def _blocked_until(self) -> float:
        """time.monotonic() before which polling is paused after a CDN block."""
        return self.hass.data.get(_EDGE_BLOCK_KEY, {}).get(self._entry.entry_id, 0.0)

    @_blocked_until.setter
    def _blocked_until(self, deadline: float) -> None:
        blocks = self.hass.data.setdefault(_EDGE_BLOCK_KEY, {})
        if deadline:
            blocks[self._entry.entry_id] = deadline
        else:
            blocks.pop(self._entry.entry_id, None)

    async def async_close_session(self, *_: Any) -> None:
        """Close the HTTP session; called when the entry unloads or HA stops."""
        await self._session.close()

    async def _async_reset_session(self) -> None:
        """Swap in a fresh session (new connections, no cookies) after a CDN block."""
        old, self._session = self._session, create_session()
        await old.close()

    # ── Public helpers ─────────────────────────────────────────────────────────

    @property
    def device_info(self) -> DeviceInfo:
        """Return DeviceInfo for the EV device (used by all entity platforms)."""
        data = self.data or {}
        flex = data.get("registeredKrakenflexDevice") or {}
        ev_device = next(
            (
                d
                for d in (data.get("devices") or [])
                if d.get("deviceType") == "ELECTRIC_VEHICLES"
            ),
            {},
        )
        return DeviceInfo(
            identifiers={(DOMAIN, self.account_number)},
            name=ev_device.get("name", "E.ON Next EV"),
            manufacturer=flex.get("chargePointMake", "E.ON Next"),
            model=flex.get("chargePointModel"),
            configuration_url="https://home.eonnext.com",
        )

    @property
    def ev_device_id(self) -> str | None:
        """Return the REST API device ID for the EV (from the devices query)."""
        data = self.data or {}
        ev_device = next(
            (
                d
                for d in (data.get("devices") or [])
                if d.get("deviceType") == "ELECTRIC_VEHICLES"
            ),
            None,
        )
        return ev_device.get("id") if ev_device else None

    async def async_set_preferences(
        self,
        departure_time: str,
        target_soc: int,
    ) -> None:
        """Write autopilot departure time and target SoC via the Kraken GraphQL API.

        Uses the setVehicleChargePreferences mutation.
        departure_time must be in "HH:MM" format; target_soc is a whole percentage.
        Weekend values are read from the current coordinator state and passed through
        unchanged (the E.ON Next app has no UI for them).
        """
        # Preserve current weekend values — the mutation requires them
        prefs: dict[str, Any] = (self.data or {}).get("vehicleChargingPreferences") or {}
        wknd_time = (prefs.get("weekendTargetTime") or departure_time)[:5]
        wknd_soc = int(prefs.get("weekendTargetSoc") or target_soc)

        await self.async_graphql_mutation(
            MUTATION_SET_VEHICLE_PREFS,
            {
                "input": {
                    "accountNumber": self.account_number,
                    "weekdayTargetTime": departure_time[:5],
                    "weekdayTargetSoc": target_soc,
                    "weekendTargetTime": wknd_time,
                    "weekendTargetSoc": wknd_soc,
                }
            },
        )

    async def async_graphql_mutation(
        self, mutation: str, variables: dict[str, Any]
    ) -> dict[str, Any]:
        """Execute a GraphQL mutation and return the response data.

        Takes the same path as queries, so a change made from Home Assistant
        gets the same handling as a poll: the token is refreshed and the request
        sent again once if Kraken rejects it (a rejected token means nothing
        ran, so the change can't be applied twice), the CDN-block pause is
        respected, and connection and HTTP failures are raised as UpdateFailed,
        a HomeAssistantError, so the UI shows what went wrong.
        """
        return await self._async_graphql(mutation, variables, mutation=True)

    # ── DataUpdateCoordinator hook ─────────────────────────────────────────────

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch a fresh snapshot from the Kraken GraphQL API."""
        data = await self.async_graphql_query(
            QUERY_ALL_DATA, {"accountNumber": self.account_number}
        )

        # Cache the device ID in the config entry on first successful fetch
        flex_device = data.get("registeredKrakenflexDevice")
        if flex_device and not self.device_id:
            self.device_id = flex_device.get("krakenflexDeviceId")
            self.hass.config_entries.async_update_entry(
                self._entry,
                data={**self._entry.data, CONF_DEVICE_ID: self.device_id},
            )

        return data

    # ── Token management ───────────────────────────────────────────────────────

    async def _ensure_valid_token(self) -> None:
        """Proactively fetch a new access token if it expires within 5 minutes."""
        async with self._token_lock:
            if time.time() >= self._token_expiry - 300:
                await self._do_token_refresh()

    async def _do_token_refresh(self) -> None:
        """Exchange the stored API key for a new Kraken token."""
        if not self._api_key:
            raise ConfigEntryAuthFailed(
                "E.ON Next no longer supports email/password sign-in. "
                "Re-authenticate with your account API key."
            )

        try:
            token, expiry = await async_obtain_token(self._session, self._api_key)
        except InvalidAuthError as err:
            raise ConfigEntryAuthFailed(
                f"E.ON Next rejected the API key: {err}"
            ) from err
        except aiohttp.ClientConnectionError as err:
            raise UpdateFailed(f"Token refresh failed — connection error: {err}") from err

        self._token = token
        self._token_expiry = expiry

        # Persist the new token so it survives an HA restart
        self.hass.config_entries.async_update_entry(
            self._entry,
            data={
                **self._entry.data,
                CONF_TOKEN: self._token,
                CONF_TOKEN_EXPIRY: self._token_expiry,
            },
        )
        _LOGGER.debug("E.ON Next access token refreshed successfully")

    # ── GraphQL ────────────────────────────────────────────────────────────────

    async def async_graphql_query(
        self, query: str, variables: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Run a GraphQL query with a valid token and return the data dict.

        Shared by the EV and energy coordinators. Raises UpdateFailed on API or
        connection errors and ConfigEntryAuthFailed if the API key is rejected.
        """
        return await self._async_graphql(query, variables or {}, mutation=False)

    async def _async_graphql(
        self, query: str, variables: dict[str, Any], *, mutation: bool
    ) -> dict[str, Any]:
        """Send a query or mutation, handling tokens, CDN blocks and errors."""
        remaining = self._blocked_until - time.monotonic()
        if remaining > 0:
            raise UpdateFailed(
                "E.ON Next's CDN is blocking requests; not trying again for "
                f"{int(remaining // 60) + 1} min"
            )

        try:
            await self._ensure_valid_token()
            data = await self._graphql_query(query, variables, mutation, retried=False)
        except ConfigEntryAuthFailed:
            raise
        except aiohttp.ClientConnectionError as err:
            raise UpdateFailed(f"Cannot connect to E.ON Next: {err}") from err
        except TimeoutError as err:
            raise UpdateFailed("Timed out waiting for E.ON Next") from err
        except aiohttp.ClientResponseError as err:
            if is_edge_block(err.status, err.headers or {}):
                # Retries on fresh connections already failed in async_post
                self._blocked_until = time.monotonic() + EDGE_BLOCK_BACKOFF
                # Whatever the CDN has against this session, the next attempt
                # (after the pause) must not inherit it
                await self._async_reset_session()
                _LOGGER.warning(
                    "E.ON Next's CDN is still blocking requests after retrying; "
                    "pausing for %s min",
                    EDGE_BLOCK_BACKOFF // 60,
                )
            raise UpdateFailed(f"E.ON Next API error {err.status}: {err.message}") from err

        self._blocked_until = 0.0
        return data

    async def _graphql_query(
        self, query: str, variables: dict[str, Any], mutation: bool, retried: bool
    ) -> dict[str, Any]:
        """POST a query or mutation, refreshing the token once if Kraken rejects it."""
        payload = {"query": query, "variables": variables}
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
        }

        async with async_post(
            self._session, json=payload, headers=headers
        ) as response:
            if response.status == 401 and not retried:
                # Token rejected mid-session — refresh once and retry
                _LOGGER.debug("Got 401 from GraphQL; refreshing token and retrying")
                async with self._token_lock:
                    await self._do_token_refresh()
                return await self._graphql_query(query, variables, mutation, retried=True)
            await async_check_response(
                response, "GraphQL mutation" if mutation else "GraphQL query"
            )
            result = await response.json()

        if "errors" in result:
            # Check specifically for JWT expiry errors and retry once
            if not retried and any(
                _is_token_expiry(error, strict=mutation) for error in result["errors"]
            ):
                _LOGGER.debug("JWT expired in GraphQL error; refreshing and retrying")
                async with self._token_lock:
                    await self._do_token_refresh()
                return await self._graphql_query(query, variables, mutation, retried=True)
            msgs = [_describe_graphql_error(e) for e in result["errors"]]
            prefix = "GraphQL mutation failed" if mutation else "GraphQL errors"
            raise UpdateFailed(f"{prefix}: {'; '.join(msgs)}")

        return result.get("data", {})
