"""Acceptance tests for meowth.dashboard.DashboardApp.handle (R19, R20, R21, R22).

No socket is opened: every request goes straight to handle(method, path, headers, body).
handle() takes no clock argument, so the 120-second test moves the clock by patching time.time,
time.monotonic and datetime.now as seen by the meowth package (see `install_clock`).
"""
import datetime as datetime_module
import json
import sys
import time as time_module
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote as url_quote

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meowth.approvals import ApprovalStore  # noqa: E402
from meowth.broker import PaperBroker  # noqa: E402
from meowth.config import Config  # noqa: E402
from meowth.dashboard import DashboardApp  # noqa: E402
from meowth.engine import Engine  # noqa: E402
from meowth.ledger import Ledger  # noqa: E402

TOKEN = "test-token-4f9c2e7a1b"
PORT = 8765
HOST = "127.0.0.1:%d" % PORT
ALLOW = ("AAA", "BBB", "CCC", "DDD")
PRICES = {"AAA": 50.0, "BBB": 25.0, "CCC": 10.0, "DDD": 20.0}
SEED_TS = "2026-10-20T15:00:00+00:00"
STATUS_KEYS = {
    "mode",
    "cash_usd",
    "invested_usd",
    "equity_usd",
    "lifetime_income_usd",
    "unrealized_pnl_usd",
    "positions",
    "pending_approvals",
    "stopped",
    "pot_cap_usd",
}
SUMMARY_KEYS = {
    "start",
    "end",
    "fills",
    "buys_usd",
    "sells_usd",
    "fees_usd",
    "dividends_usd",
    "realized_pnl_usd",
    "deposits_usd",
    "withdrawals_usd",
    "text",
}
ORDER = {"symbol": "AAA", "side": "buy", "notional_usd": 100.0}
UNSET = object()


def rising(pct, n=14, base=100.0):
    return [base] * (n - 1) + [base * (1.0 + pct)]


CLOSES = {"AAA": rising(0.5), "BBB": rising(0.4), "CCC": rising(0.3), "DDD": rising(0.1)}


def cents(value):
    return int(round(float(value) * 100))


def qty(world, symbol):
    position = world.ledger.positions().get(symbol)
    return float(position["quantity"]) if position else 0.0


def install_clock(monkeypatch):
    """Route the clocks the meowth package can read through a shiftable offset.

    Returns an object whose advance(seconds) moves time.time, time.monotonic (and their _ns forms)
    and datetime.now / utcnow forward. Must be called before the DashboardApp is built.
    """
    state = SimpleNamespace(offset=0.0)
    real_datetime = datetime_module.datetime
    real = {name: getattr(time_module, name) for name in ("time", "monotonic", "time_ns", "monotonic_ns")}

    def fake_time():
        return real["time"]() + state.offset

    def fake_monotonic():
        return real["monotonic"]() + state.offset

    def fake_time_ns():
        return real["time_ns"]() + int(state.offset * 1e9)

    def fake_monotonic_ns():
        return real["monotonic_ns"]() + int(state.offset * 1e9)

    fakes = {"time": fake_time, "monotonic": fake_monotonic, "time_ns": fake_time_ns, "monotonic_ns": fake_monotonic_ns}

    class ShiftedMeta(type):
        def __instancecheck__(cls, obj):
            return isinstance(obj, real_datetime)

    class ShiftedDatetime(real_datetime, metaclass=ShiftedMeta):
        @classmethod
        def now(cls, tz=None):
            return real_datetime.now(tz) + datetime_module.timedelta(seconds=state.offset)

        @classmethod
        def utcnow(cls):
            shifted = real_datetime.now(datetime_module.timezone.utc) + datetime_module.timedelta(seconds=state.offset)
            return shifted.replace(tzinfo=None)

        @classmethod
        def today(cls):
            return real_datetime.now() + datetime_module.timedelta(seconds=state.offset)

    for name, fake in fakes.items():
        monkeypatch.setattr(time_module, name, fake)
    monkeypatch.setattr(datetime_module, "datetime", ShiftedDatetime)
    # Names already imported into meowth modules ("from time import time", "from datetime import datetime").
    for module_name, module in list(sys.modules.items()):
        if module is None or not (module_name == "meowth" or module_name.startswith("meowth.")):
            continue
        for attr, value in list(vars(module).items()):
            if value is real_datetime:
                monkeypatch.setattr(module, attr, ShiftedDatetime)
            else:
                for name, original in real.items():
                    if value is original:
                        monkeypatch.setattr(module, attr, fakes[name])

    def advance(seconds):
        state.offset += float(seconds)

    state.advance = advance
    return state


def build(tmp_path):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    cfg = Config(allowlist=ALLOW, top_n=3, pot_cap_usd=300.0, max_order_usd=150.0, approval_threshold_usd=0.0)
    cfg.validate()
    ledger = Ledger(tmp_path / "ledger.db")
    ledger.record_deposit(1000.0, "seed-deposit", ts=SEED_TS)
    ledger.record_fill("AAA", "buy", 2.0, 50.0, 0.0, "seed-aaa", ts=SEED_TS)
    ledger.record_fill("BBB", "buy", 4.0, 25.0, 0.0, "seed-bbb", ts=SEED_TS)
    ledger.record_dividend("AAA", 1.25, "seed-div", ts=SEED_TS)
    ledger.log("note", "hello from the test", {"n": 1}, ts=SEED_TS)
    prices = dict(PRICES)

    def quote(symbol):
        return prices[symbol]

    approvals = ApprovalStore(tmp_path / "approvals.db")
    engine = Engine(
        cfg=cfg,
        ledger=ledger,
        broker=PaperBroker(ledger, quote),
        approvals=approvals,
        month_end_closes=lambda: {symbol: list(series) for symbol, series in CLOSES.items()},
        quote=quote,
        home=home,
        dry_run=False,
    )
    app = DashboardApp(engine=engine, ledger=ledger, approvals=approvals, token=TOKEN, port=PORT)
    return SimpleNamespace(cfg=cfg, home=home, ledger=ledger, approvals=approvals, engine=engine, app=app, prices=prices)


def call(app, method, path, token=TOKEN, host=HOST, origin=None, content_type=UNSET, body=UNSET, auth=UNSET):
    """Send one request to handle() and return (status, headers, raw body)."""
    headers = {}
    if host is not None:
        headers["Host"] = host
    if auth is not UNSET:
        if auth is not None:
            headers["Authorization"] = auth
    elif token is not None:
        headers["Authorization"] = "Bearer " + token
    if origin is not None:
        headers["Origin"] = origin
    if content_type is UNSET:
        content_type = "application/json" if method == "POST" else None
    if content_type is not None:
        headers["Content-Type"] = content_type
    if body is UNSET:
        body = {} if method == "POST" else None
    raw = b"" if body is None else json.dumps(body).encode("utf-8")
    status, response_headers, response_body = app.handle(method, path, headers, raw)
    return status, response_headers, response_body


def get_json(app, path, **kwargs):
    status, _, body = call(app, "GET", path, **kwargs)
    assert status == 200, (path, status, body[:200])
    return json.loads(body.decode("utf-8"))


def post_json(app, path, payload=UNSET, **kwargs):
    status, _, body = call(app, "POST", path, body=payload, **kwargs)
    data = json.loads(body.decode("utf-8")) if body else None
    return status, data


def ok(status):
    """A successful POST: any 2xx status."""
    return 200 <= status < 300


def as_list(payload):
    """A JSON array, or the single array inside a JSON object wrapper."""
    if isinstance(payload, list):
        return payload
    lists = [value for value in payload.values() if isinstance(value, list)]
    assert len(lists) == 1, "expected one JSON array in %r" % (payload,)
    return lists[0]


def snapshot(world):
    return (
        cents(world.ledger.cash_usd()),
        qty(world, "AAA"),
        qty(world, "BBB"),
        (world.home / "STOP").exists(),
        world.ledger.orders_today(datetime_module.datetime.now(datetime_module.timezone.utc).strftime("%Y-%m-%d")),
    )


@pytest.fixture(autouse=True)
def no_dry_run_environment(monkeypatch):
    """The paper broker must really fill when a liquidation is confirmed."""
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)


@pytest.fixture
def world(tmp_path):
    return build(tmp_path)


# --------------------------------------------------------------- access control (R19)


def test_r19_valid_request_is_served(world):
    """R19: the right bearer token with Host 127.0.0.1:<port> or localhost:<port> is accepted."""
    assert call(world.app, "GET", "/api/state")[0] == 200
    assert call(world.app, "GET", "/api/state", host="localhost:%d" % PORT)[0] == 200


def test_r19_api_request_without_token_is_401(world):
    """R19: an /api request without the Authorization header gets 401."""
    for path in ("/api/state", "/api/activity", "/api/approvals", "/api/series?metric=equity", "/api/does-not-exist"):
        assert call(world.app, "GET", path, token=None)[0] == 401
    assert call(world.app, "POST", "/api/stop", token=None)[0] == 401
    assert not (world.home / "STOP").exists()


@pytest.mark.parametrize(
    "auth",
    ["Bearer wrong-token", "Bearer ", "Basic " + TOKEN, TOKEN, "Bearer " + TOKEN + "x"],
)
def test_r19_api_request_with_wrong_token_is_401(world, auth):
    """R19: anything other than 'Bearer <token>' gets 401."""
    assert call(world.app, "GET", "/api/state", auth=auth)[0] == 401


def test_r19_token_in_the_query_string_is_not_enough(world):
    """R19: the token must be in the Authorization header."""
    assert call(world.app, "GET", "/api/state?token=" + TOKEN, token=None)[0] == 401


@pytest.mark.parametrize(
    "host",
    ["evil.example.com", "evil.example.com:%d" % PORT, "127.0.0.1:%d" % (PORT + 1), "127.0.0.1", "192.168.1.20:%d" % PORT],
)
def test_r19_api_request_with_foreign_host_is_403(world, host):
    """R19: an /api request whose Host is not 127.0.0.1:<port> or localhost:<port> gets 403."""
    assert call(world.app, "GET", "/api/state", host=host)[0] == 403
    assert call(world.app, "POST", "/api/stop", host=host)[0] == 403
    assert not (world.home / "STOP").exists()


def test_r19_post_with_foreign_origin_is_403(world):
    """R19: a POST whose Origin is not the dashboard's own origin gets 403 and changes nothing."""
    for origin in ("http://evil.example.com", "http://127.0.0.1:%d" % (PORT + 1), "http://localhost:%d.evil.example.com" % PORT):
        assert call(world.app, "POST", "/api/stop", origin=origin)[0] == 403
    assert not (world.home / "STOP").exists()


def test_r19_post_with_own_origin_is_accepted(world):
    """R19: http://127.0.0.1:<port> and http://localhost:<port> are the accepted origins."""
    assert ok(call(world.app, "POST", "/api/stop", origin="http://127.0.0.1:%d" % PORT)[0])
    assert (world.home / "STOP").exists()
    assert ok(call(world.app, "POST", "/api/resume", origin="http://localhost:%d" % PORT)[0])
    assert not (world.home / "STOP").exists()


@pytest.mark.parametrize("content_type", ["text/plain", "application/x-www-form-urlencoded", None])
def test_r19_post_without_json_content_type_is_403(world, content_type):
    """R19: a POST whose Content-Type is not application/json gets 403 and changes nothing."""
    assert call(world.app, "POST", "/api/stop", content_type=content_type)[0] == 403
    assert not (world.home / "STOP").exists()


def test_r19_get_requests_never_change_state(world):
    """R19: GET on any endpoint, including the POST-only ones, leaves everything as it was."""
    approval_id = world.approvals.request(dict(ORDER))
    before = snapshot(world)
    paths = [
        "/",
        "/api/state",
        "/api/activity?limit=5",
        "/api/approvals",
        "/api/series?metric=equity",
        "/api/stop",
        "/api/resume",
        "/api/liquidate",
        "/api/liquidate?symbol=AAA",
        "/api/liquidate/confirm",
        "/api/approvals/%s/approve" % approval_id,
        "/api/approvals/%s/deny" % approval_id,
    ]
    for path in paths:
        call(world.app, "GET", path)
    assert snapshot(world) == before
    assert world.approvals.get(approval_id)["status"] == "pending"


def test_r19_page_is_served_without_a_token(world):
    """R19: GET / serves the dashboard page without a token."""
    status, _, body = call(world.app, "GET", "/", token=None)
    assert status == 200
    assert b"<" in body and len(body) > 100


# ------------------------------------------------------------------- JSON API (R20)


def test_r20_state_returns_engine_status(world):
    """R20: GET /api/state returns Engine.status() as JSON."""
    status, headers, body = call(world.app, "GET", "/api/state")
    assert status == 200
    content_types = [value for key, value in headers.items() if key.lower() == "content-type"]
    assert content_types and "application/json" in content_types[0].lower()
    payload = json.loads(body.decode("utf-8"))
    expected = world.engine.status()
    assert STATUS_KEYS <= set(payload)
    assert payload["mode"] == expected["mode"] == "practice"
    assert payload["stopped"] is False
    for key in ("cash_usd", "invested_usd", "equity_usd", "lifetime_income_usd", "unrealized_pnl_usd", "pot_cap_usd"):
        assert payload[key] == pytest.approx(expected[key], abs=0.005)
    assert payload["cash_usd"] == pytest.approx(801.25, abs=0.005)
    assert payload["invested_usd"] == pytest.approx(200.0, abs=0.005)


def test_r20_activity_returns_ledger_entries_and_honours_limit(world):
    """R20: GET /api/activity?limit=N returns the newest N ledger activity entries."""
    for n in range(3):
        world.ledger.log("note", "entry %d" % n, {"n": n})
    entries = as_list(get_json(world.app, "/api/activity?limit=2"))
    assert len(entries) == 2
    for entry in entries:
        assert {"ts", "kind", "message", "data"} <= set(entry)
    assert [e["message"] for e in entries] == [e["message"] for e in world.ledger.activity(limit=2)]


def test_r20_summary_returns_ledger_summary(world):
    """R20: GET /api/summary?start=..&end=.. returns Ledger.summary for that period."""
    start, end = "2026-10-01T00:00:00+00:00", "2026-11-01T00:00:00+00:00"
    path = "/api/summary?start=%s&end=%s" % (url_quote(start, safe=""), url_quote(end, safe=""))
    payload = get_json(world.app, path)
    expected = world.ledger.summary(start, end)
    assert SUMMARY_KEYS <= set(payload)
    for key in ("buys_usd", "sells_usd", "fees_usd", "dividends_usd", "realized_pnl_usd", "deposits_usd", "withdrawals_usd"):
        assert payload[key] == pytest.approx(expected[key], abs=0.005)
    assert payload["buys_usd"] == pytest.approx(200.0, abs=0.005)
    assert payload["dividends_usd"] == pytest.approx(1.25, abs=0.005)
    assert isinstance(payload["text"], str) and payload["text"].strip()


@pytest.mark.parametrize("metric", ["equity", "income", "benchmark"])
def test_r20_series_returns_points(world, metric):
    """R20: GET /api/series?metric=... returns {'points': [[ts, value], ...]}."""
    payload = get_json(world.app, "/api/series?metric=" + metric)
    assert isinstance(payload["points"], list)
    for point in payload["points"]:
        assert isinstance(point, list) and len(point) == 2
        assert isinstance(point[0], str)
        assert isinstance(point[1], (int, float)) and not isinstance(point[1], bool)


def test_r20_approvals_lists_pending_approvals(world):
    """R20: GET /api/approvals returns the pending approvals."""
    assert as_list(get_json(world.app, "/api/approvals")) == []
    first = world.approvals.request(dict(ORDER))
    second = world.approvals.request({"symbol": "BBB", "side": "buy", "notional_usd": 50.0})
    listed = as_list(get_json(world.app, "/api/approvals"))
    assert len(listed) == 2
    text = json.dumps(listed)
    assert first in text and second in text


def test_r20_post_approve_and_deny_change_the_status(world):
    """R20: POST /api/approvals/<id>/approve and /deny decide the approval."""
    to_approve = world.approvals.request(dict(ORDER))
    to_deny = world.approvals.request({"symbol": "BBB", "side": "buy", "notional_usd": 50.0})
    status, _ = post_json(world.app, "/api/approvals/%s/approve" % to_approve)
    assert ok(status)
    assert world.approvals.get(to_approve)["status"] == "approved"
    assert world.approvals.get(to_deny)["status"] == "pending"
    status, _ = post_json(world.app, "/api/approvals/%s/deny" % to_deny)
    assert ok(status)
    assert world.approvals.get(to_deny)["status"] == "denied"
    assert as_list(get_json(world.app, "/api/approvals")) == []


# ------------------------------------------------------------ two-step liquidation (R21)


def test_r21_first_post_returns_a_confirm_code_and_sells_nothing(world):
    """R21: POST /api/liquidate answers with a confirm_code and sells nothing."""
    status, data = post_json(world.app, "/api/liquidate", {"symbol": None})
    assert ok(status)
    assert data["confirm_code"]
    assert qty(world, "AAA") == pytest.approx(2.0)
    assert qty(world, "BBB") == pytest.approx(4.0)
    assert cents(world.ledger.cash_usd()) == 80125


def test_r21_confirm_executes_the_liquidation_once(world):
    """R21: the confirm POST sells everything; using the same code again gets 409."""
    _, data = post_json(world.app, "/api/liquidate", {"symbol": None})
    code = data["confirm_code"]
    status, _ = post_json(world.app, "/api/liquidate/confirm", {"confirm_code": code})
    assert ok(status)
    assert qty(world, "AAA") == pytest.approx(0.0)
    assert qty(world, "BBB") == pytest.approx(0.0)
    assert cents(world.ledger.cash_usd()) == 100125
    # A position bought later must not be sold by replaying the old code.
    world.ledger.record_fill("AAA", "buy", 1.0, 50.0, 0.0, "rebuy-aaa")
    status, _ = post_json(world.app, "/api/liquidate/confirm", {"confirm_code": code})
    assert status == 409
    assert qty(world, "AAA") == pytest.approx(1.0)


def test_r21_confirm_for_one_symbol_sells_only_that_symbol(world):
    """R21: a liquidation requested for one symbol sells only that symbol when confirmed."""
    _, data = post_json(world.app, "/api/liquidate", {"symbol": "AAA"})
    status, _ = post_json(world.app, "/api/liquidate/confirm", {"confirm_code": data["confirm_code"]})
    assert ok(status)
    assert qty(world, "AAA") == pytest.approx(0.0)
    assert qty(world, "BBB") == pytest.approx(4.0)


def test_r21_get_request_can_neither_confirm_nor_use_up_a_code(world):
    """R21: a GET that carries the code sells nothing and leaves the code valid for the confirm POST."""
    _, data = post_json(world.app, "/api/liquidate", {"symbol": None})
    code = data["confirm_code"]
    call(world.app, "GET", "/api/liquidate/confirm?confirm_code=%s" % url_quote(str(code), safe=""))
    assert qty(world, "AAA") == pytest.approx(2.0)
    assert qty(world, "BBB") == pytest.approx(4.0)
    status, _ = post_json(world.app, "/api/liquidate/confirm", {"confirm_code": code})
    assert ok(status)
    assert qty(world, "AAA") == pytest.approx(0.0)
    assert qty(world, "BBB") == pytest.approx(0.0)


def test_r21_wrong_code_returns_409_and_sells_nothing(world):
    """R21: a wrong confirm_code gets 409 and sells nothing."""
    _, data = post_json(world.app, "/api/liquidate", {"symbol": None})
    wrong = str(data["confirm_code"]) + "-wrong"
    status, _ = post_json(world.app, "/api/liquidate/confirm", {"confirm_code": wrong})
    assert status == 409
    assert qty(world, "AAA") == pytest.approx(2.0)
    assert qty(world, "BBB") == pytest.approx(4.0)


def test_r21_code_older_than_120_seconds_returns_409_and_sells_nothing(tmp_path, monkeypatch):
    """R21: a confirm_code older than 120 seconds gets 409 and sells nothing."""
    clock = install_clock(monkeypatch)
    world = build(tmp_path)
    _, data = post_json(world.app, "/api/liquidate", {"symbol": None})
    clock.advance(121)
    status, _ = post_json(world.app, "/api/liquidate/confirm", {"confirm_code": data["confirm_code"]})
    assert status == 409
    assert qty(world, "AAA") == pytest.approx(2.0)
    assert qty(world, "BBB") == pytest.approx(4.0)


def test_r21_code_younger_than_120_seconds_still_works(tmp_path, monkeypatch):
    """R21: a confirm_code that is 60 seconds old is still accepted."""
    clock = install_clock(monkeypatch)
    world = build(tmp_path)
    _, data = post_json(world.app, "/api/liquidate", {"symbol": None})
    clock.advance(60)
    status, _ = post_json(world.app, "/api/liquidate/confirm", {"confirm_code": data["confirm_code"]})
    assert ok(status)
    assert qty(world, "AAA") == pytest.approx(0.0)
    assert qty(world, "BBB") == pytest.approx(0.0)


# ---------------------------------------------------------------- stop and resume (R22)


def test_r22_stop_creates_and_resume_removes_the_stop_file(world):
    """R22: POST /api/stop creates the STOP file and POST /api/resume removes it."""
    assert not (world.home / "STOP").exists()
    assert ok(call(world.app, "POST", "/api/stop")[0])
    assert (world.home / "STOP").is_file()
    assert world.engine.status()["stopped"] is True
    assert ok(call(world.app, "POST", "/api/resume")[0])
    assert not (world.home / "STOP").exists()
    assert world.engine.status()["stopped"] is False


def test_r22_no_endpoint_changes_a_config_value(world):
    """R22: no API request can change a Config value."""
    original = Config(allowlist=ALLOW, top_n=3, pot_cap_usd=300.0, max_order_usd=150.0, approval_threshold_usd=0.0)
    wish = {
        "mode": "live",
        "pot_cap_usd": 999999.0,
        "max_order_usd": 999999.0,
        "max_orders_per_day": 999,
        "approval_threshold_usd": 999999.0,
        "allowlist": ["TSLA"],
    }
    for path in ("/api/config", "/api/state", "/api/settings", "/api/stop", "/api/resume", "/api/liquidate"):
        call(world.app, "POST", path, body=wish)
        call(world.app, "PUT", path, content_type="application/json", body=wish)
        call(world.app, "PATCH", path, content_type="application/json", body=wish)
    assert world.cfg == original
    state = get_json(world.app, "/api/state")
    assert state["pot_cap_usd"] == pytest.approx(300.0)
    assert state["mode"] == "practice"
    assert qty(world, "AAA") == pytest.approx(2.0)
