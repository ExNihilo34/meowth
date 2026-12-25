"""Local dashboard: a socket-free request handler plus a small HTTP server for 127.0.0.1 only.

Security model: every /api/ request needs the bearer token and a loopback Host header; POSTs
also need a JSON content type and, when the browser sends one, a same-origin Origin header.
GET requests never change state, and no endpoint can change configuration.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import secrets
import socket
import socketserver
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .approvals import ApprovalStore
from .ledger import SERIES_METRICS, Ledger
from .util import utc_now_iso

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_FILES = {
    "index.html": "text/html; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "app.css": "text/css; charset=utf-8",
    "vendor/uPlot.iife.min.js": "text/javascript; charset=utf-8",
    "vendor/uPlot.min.css": "text/css; charset=utf-8",
    "vendor/LICENSE": "text/plain; charset=utf-8",
}
CONFIRM_TTL_SECONDS = 120.0
MAX_BODY_BYTES = 65536
MAX_ACTIVITY = 1000
MAX_ENTRIES = 5000
_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
Response = tuple[int, dict[str, str], bytes]


def new_token() -> str:
    """A fresh random dashboard token."""
    return secrets.token_urlsafe(32)


class DashboardApp:
    """Turns one HTTP request into a response without touching a socket."""

    def __init__(self, engine: Any, ledger: Ledger, approvals: ApprovalStore, token: str, port: int) -> None:
        if not isinstance(token, str) or len(token) < 8:
            raise ValueError("token must be a string of at least 8 characters")
        if isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536:
            raise ValueError("port must be a whole number from 1 to 65535")
        self.engine = engine
        self.ledger = ledger
        self.approvals = approvals
        self._token = token
        self.port = port
        self._lock = threading.Lock()
        self._confirm: dict[str, tuple[str | None, float, float, datetime]] = {}

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _json(status: int, payload: Any) -> Response:
        body = json.dumps(payload, default=str).encode("utf-8")
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Content-Length": str(len(body)),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        }
        return status, headers, body

    def _error(self, status: int, message: str) -> Response:
        return self._json(status, {"error": message})

    def _hosts(self) -> set[str]:
        return {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

    def _static(self, name: str) -> Response:
        content_type = STATIC_FILES.get(name)
        if content_type is None:
            return self._error(404, "not found")
        try:
            body = (STATIC_DIR / name).read_bytes()
        except OSError:
            return self._error(404, "not found")
        headers = {
            "Content-Type": content_type,
            "Content-Length": str(len(body)),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": _CSP,
        }
        return 200, headers, body

    @staticmethod
    def _age_seconds(wall: float, mono: float, stamp: datetime) -> float:
        """Age of a confirm code by the strictest of three clocks (so no single clock can extend it)."""
        ages = []
        for read, started in ((time.time, wall), (time.monotonic, mono)):
            try:
                ages.append(float(read()) - started)
            except Exception:  # pragma: no cover - a broken clock must not grant extra time
                ages.append(float("inf"))
        ages.append((datetime.now(timezone.utc) - stamp).total_seconds())
        return max(ages)

    # ------------------------------------------------------------------ entry point

    def handle(self, method: str, path: str, headers: dict[str, str], body: bytes = b"") -> Response:
        """Answer one request: (status, headers, body)."""
        try:
            return self._handle(str(method).upper(), str(path), headers or {}, body or b"")
        except Exception:
            log.exception("Dashboard request failed")
            return self._error(500, "internal error")

    def _handle(self, method: str, raw_path: str, raw_headers: dict[str, str], body: bytes) -> Response:
        headers = {str(key).lower(): str(value) for key, value in raw_headers.items()}
        parts = urlsplit(raw_path)
        path = parts.path
        query = parse_qs(parts.query, keep_blank_values=True)

        if not path.startswith("/api/") and path != "/api":
            if method not in ("GET", "HEAD"):
                return self._error(405, "method not allowed")
            if path in ("/", "/index.html"):
                return self._static("index.html")
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            return self._error(404, "not found")

        supplied = headers.get("authorization", "")
        expected = f"Bearer {self._token}"
        if not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
            status, out, payload = self._error(401, "missing or wrong token")
            out["WWW-Authenticate"] = "Bearer"
            return status, out, payload
        if headers.get("host", "").strip().lower() not in self._hosts():
            return self._error(403, "forbidden host")

        if method == "GET":
            return self._get(path, query)
        if method == "POST":
            content_type = headers.get("content-type", "").split(";")[0].strip().lower()
            if content_type != "application/json":
                return self._error(403, "POST needs Content-Type application/json")
            origin = headers.get("origin")
            if origin is not None and origin.strip().lower() not in {f"http://{host}" for host in self._hosts()}:
                return self._error(403, "forbidden origin")
            if len(body) > MAX_BODY_BYTES:
                return self._error(413, "request body too large")
            payload: Any = {}
            if body.strip():
                try:
                    payload = json.loads(body.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    return self._error(400, "body is not valid JSON")
            return self._post(path, payload)
        return self._error(405, "method not allowed")

    # ------------------------------------------------------------------ GET (read only)

    def _get(self, path: str, query: dict[str, list[str]]) -> Response:
        def first(name: str) -> str | None:
            values = query.get(name)
            return values[0] if values else None

        if path == "/api/state":
            return self._json(200, self.engine.status())
        if path == "/api/activity":
            limit = 100
            if first("limit") is not None:
                try:
                    limit = int(first("limit"))
                except ValueError:
                    return self._error(400, "limit must be a whole number")
                if limit < 0:
                    return self._error(400, "limit must be zero or more")
            kind = first("kind") or None
            since = first("since") or None
            return self._json(200, self.ledger.activity(limit=min(limit, MAX_ACTIVITY), since=since, kind=kind))
        if path == "/api/summary":
            start, end = first("start"), first("end")
            if not start or not end:
                return self._error(400, "start and end are required")
            try:
                return self._json(200, self.ledger.summary(start, end))
            except ValueError as exc:
                return self._error(400, str(exc))
        if path == "/api/series":
            metric = first("metric")
            if metric not in SERIES_METRICS:
                return self._error(400, "metric must be equity, income or benchmark")
            return self._json(200, {"points": self.ledger.series(metric)})
        if path == "/api/entries":  # 2.1.0: the books themselves, for the window's Performance and Holdings pages
            return self._json(200, {"entries": self.ledger.entries(MAX_ENTRIES)})
        if path == "/api/approvals":
            return self._json(200, self.approvals.pending())
        return self._error(404, "not found")

    # ------------------------------------------------------------------ POST (actions)

    def _post(self, path: str, payload: Any) -> Response:
        segments = path.strip("/").split("/")
        if len(segments) == 4 and segments[:2] == ["api", "approvals"] and segments[3] in ("approve", "deny"):
            return self._decide(segments[2], segments[3])
        if path == "/api/stop":
            stop_file = self.engine.stop_file
            stop_file.parent.mkdir(parents=True, exist_ok=True)
            if not stop_file.exists():
                stop_file.write_text(f"Stopped from the dashboard at {utc_now_iso()}\n", encoding="utf-8")
                self.ledger.log("stop", "Stop pressed on the dashboard: no new buys until Resume", {"by": "dashboard"})
            return self._json(200, {"ok": True, "stopped": True})
        if path == "/api/resume":
            stop_file = self.engine.stop_file
            if stop_file.exists():
                stop_file.unlink()
                self.ledger.log("resume", "Resume pressed on the dashboard: buying is allowed again", {"by": "dashboard"})
            return self._json(200, {"ok": True, "stopped": False})
        if path == "/api/halt":  # 1.4.0: nothing at all is sent to the broker until /api/unhalt
            self.engine.set_halt("Halt pressed on the dashboard or in the window", "the owner (dashboard)")
            return self._json(200, {"ok": True, "halted": True})
        if path == "/api/unhalt":
            self.engine.lift_halt("the owner (dashboard)")
            return self._json(200, {"ok": True, "halted": False})
        if path == "/api/liquidate":
            return self._liquidate_request(payload)
        if path == "/api/liquidate/confirm":
            return self._liquidate_confirm(payload)
        return self._error(404, "not found")

    def _decide(self, approval_id: str, action: str) -> Response:
        try:
            self.approvals.get(approval_id)
        except KeyError:
            return self._error(404, "no such approval")
        decide = self.approvals.approve if action == "approve" else self.approvals.deny
        changed = decide(approval_id, by="dashboard")
        current = self.approvals.get(approval_id)
        if changed:
            order = current.get("order", {})
            self.ledger.log(
                "approval",
                f"Owner {'approved' if action == 'approve' else 'denied'} on the dashboard: "
                f"{order.get('side')} {order.get('symbol')}",
                {"approval_id": approval_id, "decision": current["status"], "by": "dashboard"},
            )
            return self._json(200, {"ok": True, "id": approval_id, "status": current["status"]})
        return self._json(409, {"ok": False, "id": approval_id, "status": current["status"],
                                "error": f"this approval is already {current['status']}"})

    def _liquidate_request(self, payload: Any) -> Response:
        if not isinstance(payload, dict) or "symbol" not in payload:
            return self._error(400, "body must be {\"symbol\": \"SPY\"} or {\"symbol\": null}")
        symbol = payload["symbol"]
        if symbol is not None and (not isinstance(symbol, str) or not symbol.strip() or len(symbol) > 16):
            return self._error(400, "symbol must be a short string or null")
        code = secrets.token_urlsafe(9)
        with self._lock:
            for old in [key for key, item in self._confirm.items() if self._age_seconds(*item[1:]) > CONFIRM_TTL_SECONDS]:
                del self._confirm[old]
            self._confirm[code] = (
                symbol.strip() if isinstance(symbol, str) else None,
                time.time(), time.monotonic(), datetime.now(timezone.utc),
            )
        return self._json(200, {"confirm_code": code, "symbol": symbol, "expires_in_seconds": int(CONFIRM_TTL_SECONDS)})

    def _liquidate_confirm(self, payload: Any) -> Response:
        code = payload.get("confirm_code") if isinstance(payload, dict) else None
        if not isinstance(code, str) or not code:
            return self._error(409, "confirm_code is missing")
        with self._lock:
            entry = None
            for known in list(self._confirm):
                if hmac.compare_digest(known.encode("utf-8"), code.encode("utf-8")):
                    entry = self._confirm.pop(known)  # single use, whatever happens next
                    break
        if entry is None:
            return self._error(409, "confirm code is wrong or was already used")
        symbol, wall, mono, stamp = entry
        if self._age_seconds(wall, mono, stamp) > CONFIRM_TTL_SECONDS:
            return self._error(409, "confirm code is older than 120 seconds; press Liquidate again")
        results = self.engine.liquidate(symbol)
        failed = [item for item in results if item.get("status") in ("error", "refused", "rejected")]
        still_open = [item for item in results if item.get("status") in ("open", "submitted", "uncertain", "not_found")]
        message = ""
        if failed:
            message = "Not sold: " + "; ".join(f"{item.get('symbol')}: {item.get('reason')}" for item in failed)
        return self._json(200, {
            "ok": not failed, "symbol": symbol, "sold": results, "failed": len(failed), "open": len(still_open),
            "message": message,
        })


# --------------------------------------------------------------------------- HTTP server


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Meowth"
    sys_version = ""
    timeout = 15

    def _serve(self) -> None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY_BYTES:
            status, headers, body = 413, {"Content-Type": "application/json", "Connection": "close"}, b'{"error": "request body too large"}'
            headers["Content-Length"] = str(len(body))
            self.close_connection = True
        else:
            data = self.rfile.read(length) if length else b""
            app = self.server.app  # type: ignore[attr-defined]
            status, headers, body = app.handle(self.command, self.path, dict(self.headers.items()), data)
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    do_GET = do_POST = do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _serve

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - signature fixed by the base class
        log.debug("dashboard %s", format % args)


class DashboardServer(ThreadingHTTPServer):
    """HTTP server for the dashboard, bound to 127.0.0.1 only and never sharing its port."""

    allow_reuse_address = False
    allow_reuse_port = False
    daemon_threads = True
    HOST = "127.0.0.1"

    def __init__(self, port: int, app: DashboardApp | None = None) -> None:
        self.app = app
        super().__init__((self.HOST, port), _Handler)

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        socketserver.TCPServer.server_bind(self)  # skips HTTPServer's reverse-DNS lookup
        self.server_name = self.HOST
        self.server_port = self.server_address[1]


def bind_server(preferred_port: int, allow_fallback: bool = True) -> DashboardServer:
    """Bind the dashboard to 127.0.0.1:<preferred_port>; when it is taken, to a free port."""
    try:
        return DashboardServer(preferred_port)
    except OSError as exc:
        if not allow_fallback:
            raise
        log.warning("Dashboard port %s is not available (%s); using a free port instead", preferred_port, exc)
        return DashboardServer(0)
