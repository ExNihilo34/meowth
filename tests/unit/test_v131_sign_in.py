"""1.3.1: the Robinhood sign-in hands the answer's `iss` on (1.3.0 dropped it and every sign-in was refused),
and a failed connection names its real cause instead of "ExceptionGroup"."""

from __future__ import annotations

import asyncio
import socket
import urllib.request

import pytest

from meowth import mcp_client


def test_callback_fields_keeps_code_state_and_issuer():
    target = "/callback?code=abc123&state=xyz&iss=https%3A%2F%2Frobinhood.com"
    assert mcp_client.callback_fields(target) == ("abc123", "xyz", "https://robinhood.com", None)
    assert mcp_client.callback_fields("/callback?code=abc") == ("abc", None, None, None)
    assert mcp_client.callback_fields("/callback?error=access_denied") == (None, None, None, "access_denied")
    assert mcp_client.callback_fields("/favicon.ico") == (None, None, None, None)
    assert mcp_client.callback_fields("") == (None, None, None, None)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _visit(port: int, path: str) -> str:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"http://127.0.0.1:{port}{path}", timeout=5) as answer:
        return answer.read().decode("utf-8")


def test_the_local_callback_returns_the_issuer_with_the_code():
    port = _free_port()

    async def scenario():
        waiting = asyncio.ensure_future(mcp_client._wait_for_callback(port))
        await asyncio.sleep(0.2)
        loop = asyncio.get_running_loop()
        stray = await loop.run_in_executor(None, _visit, port, "/favicon.ico")   # a stray request does not end it
        page = await loop.run_in_executor(None, _visit, port, "/callback?code=c0de&state=st&iss=https%3A%2F%2Fissuer.example")
        return stray, page, await asyncio.wait_for(waiting, 5)

    stray, page, result = asyncio.run(scenario())
    assert "did not complete" in stray and "connected to Robinhood" in page
    assert result == ("c0de", "st", "https://issuer.example")


def test_a_refused_sign_in_is_reported_as_refused():
    port = _free_port()

    async def scenario():
        waiting = asyncio.ensure_future(mcp_client._wait_for_callback(port))
        await asyncio.sleep(0.2)
        await asyncio.get_running_loop().run_in_executor(None, _visit, port, "/callback?error=access_denied")
        return await asyncio.wait_for(waiting, 5)

    with pytest.raises(mcp_client.McpError, match="refused: access_denied"):
        asyncio.run(scenario())


def test_root_cause_names_the_innermost_error_and_hides_long_values():
    inner = ValueError("Authorization response missing iss parameter")
    group = ExceptionGroup("unhandled errors in a TaskGroup", [ExceptionGroup("again", [inner])])
    assert mcp_client.root_cause(group) == "ValueError: Authorization response missing iss parameter"
    assert mcp_client.root_cause(inner) == "ValueError: Authorization response missing iss parameter"
    assert mcp_client.root_cause(None) == "no reason was given"
    secretish = "A" * 40
    shown = mcp_client.root_cause(RuntimeError(f"token {secretish} was rejected"))
    assert secretish not in shown and "<hidden>" in shown and len(shown) < 330


def test_the_connector_passes_the_issuer_to_the_library():
    source = open(mcp_client.__file__, encoding="utf-8").read()
    assert "AuthorizationCodeResult(code=code, state=state, iss=iss)" in source
