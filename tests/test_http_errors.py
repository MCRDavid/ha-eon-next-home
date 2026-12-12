"""Non-2xx responses from E.ON Next are logged with their body."""

import logging
from unittest.mock import patch

import aiohttp
import pytest
from aiohttp import web

from custom_components.eon_next_home import auth

pytestmark = pytest.mark.usefixtures("socket_enabled")

WAF_PAGE = "<html><head><title>403 Forbidden</title></head>\n<body>Request blocked</body></html>"


async def _server(aiohttp_server, status, body, headers=None):
    async def handler(request):
        return web.Response(status=status, text=body, headers=headers or {})

    app = web.Application()
    app.router.add_post("/v1/graphql/", handler)
    return await aiohttp_server(app)


async def test_token_exchange_403_logs_body(aiohttp_server, caplog):
    server = await _server(
        aiohttp_server, 403, WAF_PAGE, {"X-Kraken-Correlation-ID": "abc-123"}
    )
    caplog.set_level(logging.WARNING)
    async with aiohttp.ClientSession() as session:
        with patch.object(auth, "GRAPHQL_URL", str(server.make_url("/v1/graphql/"))):
            with pytest.raises(aiohttp.ClientResponseError) as exc:
                await auth.async_obtain_token(session, "sk_live_x")

    assert exc.value.status == 403
    assert "token exchange" in exc.value.message
    assert "Request blocked" in exc.value.message
    log = caplog.text
    assert "token exchange returned HTTP 403 Forbidden" in log
    assert "abc-123" in log
    assert "Request blocked" in log
    assert "sk_live_x" not in log
    # Whitespace in HTML is collapsed onto one line
    assert "\n<body>" not in log


async def test_body_is_truncated(aiohttp_server, caplog):
    server = await _server(aiohttp_server, 429, "x" * 5000)
    caplog.set_level(logging.WARNING)
    async with aiohttp.ClientSession() as session:
        with patch.object(auth, "GRAPHQL_URL", str(server.make_url("/v1/graphql/"))):
            with pytest.raises(aiohttp.ClientResponseError) as exc:
                await auth.async_get_account_numbers(session, "tok")

    assert exc.value.status == 429
    assert "account lookup" in exc.value.message
    assert "x" * 500 in caplog.text
    assert "x" * 501 not in caplog.text


async def test_success_passes_through(aiohttp_server, caplog):
    server = await _server(
        aiohttp_server,
        200,
        '{"data": {"obtainKrakenToken": {"token": "t", "payload": {"exp": 42}}}}',
        {"Content-Type": "application/json"},
    )
    async with aiohttp.ClientSession() as session:
        with patch.object(auth, "GRAPHQL_URL", str(server.make_url("/v1/graphql/"))):
            assert await auth.async_obtain_token(session, "k") == ("t", 42)
    assert "returned HTTP" not in caplog.text
