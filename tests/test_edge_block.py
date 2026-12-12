"""A CDN 403 is retried on a fresh connection, then polling backs off."""

import time
from unittest.mock import patch

import aiohttp
import pytest
from aiohttp import web
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.eon_next_home import auth
from custom_components.eon_next_home import coordinator as coord_mod
from custom_components.eon_next_home.const import DOMAIN

pytestmark = pytest.mark.usefixtures("socket_enabled")

HTML = "<html><body>403 ERROR Request blocked</body></html>"
OK = '{"data": {"obtainKrakenToken": {"token": "t", "payload": {"exp": 42}}}}'


async def _server(aiohttp_server, blocked_first, json_403=False):
    hits = {"n": 0}

    async def handler(request):
        hits["n"] += 1
        if hits["n"] <= blocked_first:
            if json_403:
                return web.json_response({"errors": [{"message": "no"}]}, status=403)
            return web.Response(
                status=403,
                text=HTML,
                content_type="text/html",
                headers={"Server": "CloudFront", "X-Amz-Cf-Pop": "LHR1-P1"},
            )
        return web.Response(text=OK, content_type="application/json")

    app = web.Application()
    app.router.add_post("/v1/graphql/", handler)
    return await aiohttp_server(app), hits


async def test_retries_then_succeeds(aiohttp_server, caplog):
    server, hits = await _server(aiohttp_server, blocked_first=2)
    async with aiohttp.ClientSession() as session:
        with patch.object(auth, "GRAPHQL_URL", str(server.make_url("/v1/graphql/"))):
            assert await auth.async_obtain_token(session, "k") == ("t", 42)
    assert hits["n"] == 3
    assert "LHR1-P1" in caplog.text


async def test_gives_up_after_three_attempts(aiohttp_server):
    server, hits = await _server(aiohttp_server, blocked_first=99)
    async with aiohttp.ClientSession() as session:
        with patch.object(auth, "GRAPHQL_URL", str(server.make_url("/v1/graphql/"))):
            with pytest.raises(aiohttp.ClientResponseError) as exc:
                await auth.async_obtain_token(session, "k")
    assert exc.value.status == 403
    assert hits["n"] == 3


async def test_json_403_is_not_retried(aiohttp_server):
    server, hits = await _server(aiohttp_server, blocked_first=99, json_403=True)
    async with aiohttp.ClientSession() as session:
        with patch.object(auth, "GRAPHQL_URL", str(server.make_url("/v1/graphql/"))):
            with pytest.raises(aiohttp.ClientResponseError):
                await auth.async_obtain_token(session, "k")
    assert hits["n"] == 1


async def test_polling_pauses_after_block_and_resumes(hass, aiohttp_server):
    server, hits = await _server(aiohttp_server, blocked_first=3)
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"account_number": "A-1", "api_key": "k", "token": "", "token_expiry": 0},
    )
    entry.add_to_hass(hass)
    coord = coord_mod.EonNextEVCoordinator(hass, entry)
    try:
        url = str(server.make_url("/v1/graphql/"))
        with patch.object(auth, "GRAPHQL_URL", url):
            with pytest.raises(UpdateFailed, match="403"):
                await coord.async_graphql_query("query { x }")
            assert hits["n"] == 3
            # Paused: no further requests are sent
            with pytest.raises(UpdateFailed, match="blocking requests"):
                await coord.async_graphql_query("query { x }")
            assert hits["n"] == 3
            # Once the pause ends the next poll goes through
            coord._blocked_until = time.monotonic() - 1
            with patch.object(coord, "_graphql_query", return_value={"ok": 1}):
                assert await coord.async_graphql_query("query { x }") == {"ok": 1}
        assert coord._blocked_until == 0.0
    finally:
        await coord.async_close_session()
