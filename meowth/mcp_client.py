"""Optional connector to Robinhood's remote Trading MCP server.

This module turns the server at MCP_URL into the one function RobinhoodBroker needs:
`call_tool(name, args) -> dict`. It is the only place in Meowth that opens a network connection
to the broker, it is imported lazily (never by tests), and it needs the optional `mcp` package.

Sign-in is OAuth in the owner's own browser: Meowth prints an address, the owner signs in at
Robinhood, and the resulting tokens are kept in `<home>/data/mcp_auth.json` (never logged).

Safety: only tool names on the broker allow-list are passed on; every call has a timeout;
read-only tools are retried a bounded number of times; order tools are never retried here (an
uncertain order is reconciled by RobinhoodBroker first); with DRY_RUN or TRIUMVIRATE_SANDBOX set
nothing is sent at all.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import json
import logging
import os
import threading
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

from . import __version__
from .broker import ALLOWED_TOOLS
from .util import external_actions_blocked, read_text_with_retry, replace_with_retry

log = logging.getLogger(__name__)

MCP_URL = "https://agent.robinhood.com/mcp/trading"
DEFAULT_CALLBACK_PORT = 8790
CALL_TIMEOUT_SECONDS = 45.0
SIGN_IN_TIMEOUT_SECONDS = 300.0
READ_RETRIES = 2
NEVER_RETRIED = frozenset({"place_equity_order", "cancel_equity_order"})
# `doctor --broker` may call these and nothing else: all of them only read.
DOCTOR_TOOLS = frozenset(
    {
        "get_accounts",
        "get_portfolio",
        "get_equity_positions",
        "get_equity_orders",
        "get_equity_quotes",
        "get_equity_historicals",
        "get_trade_approval_setting",
    }
)
RECONNECT_FIRST_SECONDS = 5.0
RECONNECT_CAP_SECONDS = 900.0  # back-off never waits longer than 15 minutes


class McpError(RuntimeError):
    """The MCP connection or a call over it failed."""


class McpToolError(McpError):
    """The server answered, and the answer is an error."""


@dataclass
class Connection:
    call_tool: Callable[[str, dict], dict]
    close: Callable[[], None]
    generation: Callable[[], int]  # goes up by one every time the session is (re)opened
    connected: Callable[[], bool]


class _FileTokenStorage:
    """OAuth tokens and client registration in one private JSON file in the home folder."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._known: dict = {}  # 2.8.0: the last contents read or written, for when Windows refuses the file
        self._read()  # 2.10.0: known from the start, so even the first save has both parts

    def _read(self) -> dict:
        try:
            data = json.loads(read_text_with_retry(self.path))
        except (FileNotFoundError, ValueError):
            return {}
        except OSError:  # refused, not empty: never let a new token erase the registration next to it, or the reverse
            return dict(self._known)
        data = data if isinstance(data, dict) else {}
        self._known = dict(data)
        return data

    def _write(self, key: str, value: Any) -> None:
        data = self._read()
        data[key] = value
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        replace_with_retry(tmp, self.path)
        self._known = dict(data)
        from .app import restrict_to_owner  # this file holds the Robinhood sign-in: current user only

        restrict_to_owner(self.path)

    async def get_tokens(self):
        from mcp.shared.auth import OAuthToken

        stored = self._read().get("tokens")
        return OAuthToken.model_validate(stored) if stored else None

    async def set_tokens(self, tokens) -> None:
        self._write("tokens", tokens.model_dump(mode="json", exclude_none=True))

    async def get_client_info(self):
        from mcp.shared.auth import OAuthClientInformationFull

        stored = self._read().get("client_info")
        return OAuthClientInformationFull.model_validate(stored) if stored else None

    async def set_client_info(self, client_info) -> None:
        self._write("client_info", client_info.model_dump(mode="json", exclude_none=True))


def root_cause(error: BaseException | None) -> str:
    """The innermost error as 'Type: message' (1.3.0 only said "ExceptionGroup"). Never holds a token:
    long unbroken values are cut out."""
    import re

    seen = 0
    while error is not None and seen < 10:
        inner = getattr(error, "exceptions", None)
        nxt = inner[0] if inner else None
        if nxt is None:
            break
        error, seen = nxt, seen + 1
    if error is None:
        return "no reason was given"
    text = re.sub(r"[A-Za-z0-9_\-.~+/=]{32,}", "<hidden>", str(error))[:300]
    return f"{type(error).__name__}: {text}"


def callback_fields(target: str) -> tuple[str | None, str | None, str | None, str | None]:
    """(code, state, iss, error) from the request target of a sign-in callback.

    `iss` names who answered (RFC 9207). Robinhood sends it and the connector checks it against the
    server it asked, so it must be handed on: 1.3.0 dropped it and every sign-in was refused.
    """
    query = parse_qs(urlsplit(target).query)

    def first(name: str) -> str | None:
        values = query.get(name)
        return values[0] if values else None

    return first("code"), first("state"), first("iss"), first("error")


async def _wait_for_callback(port: int) -> tuple[str, str | None, str | None]:
    """Serve one request on 127.0.0.1:<port> and return the OAuth (code, state, iss) from its query."""
    loop = asyncio.get_running_loop()
    done: asyncio.Future = loop.create_future()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request_line = (await asyncio.wait_for(reader.readline(), 10)).decode("latin-1")
            target = request_line.split(" ")[1] if request_line.count(" ") >= 2 else ""
            code, state, iss, error = callback_fields(target)
            ok = code is not None
            body = (
                "Meowth is connected to Robinhood. You can close this tab."
                if ok else "Sign-in did not complete. You can close this tab and try again."
            ).encode("utf-8")
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\nConnection: close\r\n"
                + f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
            )
            await writer.drain()
            if not done.done():
                if ok:
                    done.set_result((code, state, iss))
                elif error is not None:
                    done.set_exception(McpError(f"sign-in was refused: {error[:200]}"))
        except Exception as exc:  # a stray request must not end the wait
            log.debug("Ignoring a malformed sign-in callback: %s", exc)
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", port)
    try:
        return await asyncio.wait_for(done, SIGN_IN_TIMEOUT_SECONDS)
    except asyncio.TimeoutError as exc:
        raise McpError("sign-in was not completed in time") from exc
    finally:
        server.close()
        await server.wait_closed()


class _Session:
    """One MCP client session kept open on its own event-loop thread."""

    def __init__(self, data_dir: Path, callback_port: int, url: str, open_browser: bool) -> None:
        self.data_dir = Path(data_dir)
        self.callback_port = callback_port
        self.url = url
        self.open_browser = open_browser
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._closing: asyncio.Event | None = None
        self._stopping = False
        self._session: Any = None
        self._error: BaseException | None = None
        self._generation = 0
        self._failures = 0
        self._restart: asyncio.Event | None = None
        self._thread = threading.Thread(target=self._run, name="meowth-mcp", daemon=True)

    # ------------------------------------------------------------------ connection

    def _auth(self) -> Any:
        from mcp.client.auth import OAuthClientProvider
        from mcp.shared.auth import OAuthClientMetadata

        redirect = f"http://127.0.0.1:{self.callback_port}/callback"

        async def show_sign_in(address: str) -> None:
            print("\nTo connect Meowth to Robinhood, sign in at this address in your browser:\n")
            print(f"  {address}\n")
            if self.open_browser:
                with contextlib.suppress(Exception):
                    webbrowser.open(address)

        async def wait_for_code() -> Any:
            code, state, iss = await _wait_for_callback(self.callback_port)
            try:
                from mcp.shared.auth import AuthorizationCodeResult  # mcp 2.x
            except ImportError:
                return code, state  # mcp 1.x
            return AuthorizationCodeResult(code=code, state=state, iss=iss)

        metadata = OAuthClientMetadata(
            client_name="Meowth",
            redirect_uris=[redirect],
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
        )
        return OAuthClientProvider(
            server_url=self.url,
            client_metadata=metadata,
            storage=_FileTokenStorage(self.data_dir / "mcp_auth.json"),
            redirect_handler=show_sign_in,
            callback_handler=wait_for_code,
        )

    @contextlib.asynccontextmanager
    async def _streams(self):
        import mcp.client.streamable_http as transport

        auth = self._auth()
        if hasattr(transport, "streamable_http_client"):  # mcp 2.x
            async with transport.create_mcp_http_client(auth=auth) as http_client:
                async with transport.streamable_http_client(self.url, http_client=http_client) as streams:
                    yield streams[0], streams[1]
        else:  # mcp 1.x
            async with transport.streamablehttp_client(self.url, auth=auth) as streams:
                yield streams[0], streams[1]

    async def _main(self) -> None:
        """Keep one session open; when it ends, reconnect with a bounded, growing wait.

        Nothing is replayed after a reconnect: no call is retried here on the caller's behalf,
        and order placement in particular is never repeated by this client.
        """
        from mcp import ClientSession

        self._closing = asyncio.Event()
        self._restart = asyncio.Event()
        wait = RECONNECT_FIRST_SECONDS
        while not self._stopping:
            self._restart.clear()
            try:
                async with self._streams() as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        self._session = session
                        self._error = None
                        self._failures = 0
                        self._generation += 1
                        wait = RECONNECT_FIRST_SECONDS
                        self._ready.set()
                        ended = [asyncio.ensure_future(self._closing.wait()), asyncio.ensure_future(self._restart.wait())]
                        try:
                            await asyncio.wait(ended, return_when=asyncio.FIRST_COMPLETED)
                        finally:
                            # 1.10.2: also when the connection drops (this wait is then interrupted from
                            # outside). Before, both helpers were left waiting for ever in that case, and one
                            # was thrown away still waiting: "Task was destroyed but it is pending!".
                            for task in ended:
                                task.cancel()
            except BaseException as exc:  # reported to whoever is waiting in connect() or call_tool()
                self._error = exc
            finally:
                self._session = None
                self._ready.set()
            if self._stopping or self._generation == 0:
                return  # closed on purpose, or the very first connection failed: connect() reports it
            log.warning(
                "The Robinhood connection was lost (%s); trying again in %.0f seconds",
                type(self._error).__name__ if self._error else "closed", wait,
            )
            try:
                await asyncio.wait_for(self._closing.wait(), timeout=wait)
            except asyncio.TimeoutError:
                pass
            wait = min(wait * 2, RECONNECT_CAP_SECONDS)

    def _finish_waiting_tasks(self) -> None:
        """1.10.2: nothing may still be waiting when the loop is closed. What is, is ended first (at most 2 s)."""
        with contextlib.suppress(Exception):
            waiting = [task for task in asyncio.all_tasks(self._loop) if not task.done()]
            for task in waiting:
                task.cancel()
            if waiting:
                self._loop.run_until_complete(asyncio.wait(waiting, timeout=2.0))

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._main())
        finally:
            self._finish_waiting_tasks()
            self._loop.close()

    def open(self) -> None:
        self._thread.start()
        if not self._ready.wait(SIGN_IN_TIMEOUT_SECONDS + 30.0):
            raise McpError("the connection was not ready in time")
        if self._session is None:
            raise McpError(f"could not connect: {root_cause(self._error)}")

    def close(self) -> None:
        self._stopping = True
        if self._closing is not None and not self._loop.is_closed():
            with contextlib.suppress(RuntimeError):
                self._loop.call_soon_threadsafe(self._closing.set)
        self._thread.join(timeout=10.0)

    # ------------------------------------------------------------------ calls

    @staticmethod
    def _to_dict(result: Any) -> dict:
        is_error = getattr(result, "isError", None)
        if is_error is None:
            is_error = getattr(result, "is_error", False)
        texts = [item.text for item in (getattr(result, "content", None) or []) if getattr(item, "text", None)]
        if is_error:
            raise McpToolError(" ".join(texts)[:500] or "the tool reported an error")
        structured = getattr(result, "structuredContent", None)
        if structured is None:
            structured = getattr(result, "structured_content", None)
        if isinstance(structured, dict):
            return structured
        text = "\n".join(texts).strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
        except ValueError:
            return {"text": text}
        return parsed if isinstance(parsed, dict) else {"items": parsed}

    async def _call(self, name: str, args: dict) -> dict:
        session = self._session
        if session is None:
            raise McpError("the connection is closed")
        return self._to_dict(await session.call_tool(name, args))

    def _transport_failure(self) -> None:
        """After three failed calls in a row, drop the session so the reconnect loop opens a new one."""
        self._failures += 1
        if self._failures >= 3 and self._restart is not None and not self._loop.is_closed():
            self._failures = 0
            with contextlib.suppress(RuntimeError):
                self._loop.call_soon_threadsafe(self._restart.set)

    def call_tool(self, name: str, args: dict) -> dict:
        if name not in ALLOWED_TOOLS:
            raise PermissionError(f"tool {name!r} is not on Meowth's allow-list")
        if external_actions_blocked():
            raise McpError("DRY_RUN or TRIUMVIRATE_SANDBOX is set: nothing is sent to the broker")
        attempts = 1 if name in NEVER_RETRIED else 1 + READ_RETRIES
        last: Exception | None = None
        for attempt in range(attempts):
            if self._session is None:
                raise McpError(
                    "not connected to Robinhood right now"
                    + (f" ({type(self._error).__name__})" if self._error else "")
                    + "; Meowth keeps trying to reconnect"
                )
            future = asyncio.run_coroutine_threadsafe(self._call(name, dict(args)), self._loop)
            try:
                answer = future.result(timeout=CALL_TIMEOUT_SECONDS)
                self._failures = 0
                return answer
            except McpToolError:
                raise  # the server answered; repeating the same call will not change its answer
            except concurrent.futures.TimeoutError as exc:
                future.cancel()
                last = McpError(f"{name} timed out after {CALL_TIMEOUT_SECONDS:.0f} seconds")
                last.__cause__ = exc
                self._transport_failure()
            except Exception as exc:
                last = exc
                self._transport_failure()
            if attempt + 1 < attempts:
                time.sleep(1.5 * (attempt + 1))
        raise McpError(f"{name} failed: {type(last).__name__}: {last}") from last


def is_available() -> bool:
    """True when the optional `mcp` package can be imported."""
    try:
        import mcp  # noqa: F401
    except ImportError:
        return False
    return True


def connect(
    data_dir: Path, callback_port: int | None = None, url: str = MCP_URL, open_browser: bool = True
) -> Connection:
    """Open the connection (signing in through the owner's browser when needed)."""
    if external_actions_blocked():
        raise McpError("DRY_RUN or TRIUMVIRATE_SANDBOX is set: no broker connection is opened")
    if not is_available():
        raise McpError("the optional 'mcp' package is not installed (pip install mcp)")
    port = callback_port if callback_port is not None else DEFAULT_CALLBACK_PORT
    session = _Session(Path(data_dir), port, url, open_browser)
    session.open()
    log.info("Connected to the Robinhood Trading MCP server (client %s)", __version__)
    return Connection(
        call_tool=session.call_tool,
        close=session.close,
        generation=lambda: session._generation,
        connected=lambda: session._session is not None,
    )


def read_only(call_tool: Callable[[str, dict], dict], allowed: frozenset[str] = DOCTOR_TOOLS) -> Callable[[str, dict], dict]:
    """Wrap call_tool so only the named read-only tools can be called (used by `doctor --broker`)."""

    def guarded(name: str, args: dict) -> dict:
        if name not in allowed:
            raise PermissionError(f"tool {name!r} is not allowed in this read-only check")
        return call_tool(name, args)

    return guarded
