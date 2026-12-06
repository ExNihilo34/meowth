"""Held-out tests for meowth.dashboard.DashboardApp.handle (R19-R22): hostile requests and code handling.

Requests go straight to handle(); no socket is opened. The clock is moved the same way as in the
visible suite (time.time, time.monotonic and datetime.now as seen by the meowth package).
"""
import datetime as datetime_module
import json
import os
import sys
import time as time_module
from types import SimpleNamespace
from urllib.parse import quote as url_quote

import pytest

_ROOT = os.environ.get("MEOWTH_PROJECT_ROOT")
if _ROOT and _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from meowth.approvals import ApprovalStore  # noqa: E402
from meowth.broker import PaperBroker  # noqa: E402
from meowth.config import Config  # noqa: E402
from meowth.dashboard import DashboardApp  # noqa: E402
from meowth.engine import Engine  # noqa: E402
from meowth.ledger import Ledger  # noqa: E402

TOKEN = "heldout-7d1e0c44a9b2f6"
PORT = 49231
HOST = "localhost:%d" % PORT
ORIGIN = "http://localhost:%d" % PORT
ALLOW = ("SPY", "QQQ", "TLT", "GLD", "IWM")
PRICES = {"SPY": 40.0, "QQQ": 80.0, "TLT": 12.5, "GLD": 100.0, "IWM": 16.0}
SEED_TS = "2026-08-12T14:00:00+00:00"
UNSET = object()


def rising(pct, n=18, base=64.0):
    return [base] * (n - 1) + [base * (1.0 + pct)]


CLOSES = {"QQQ": rising(0.6), "SPY": rising(0.45), "GLD": rising(0.2), "IWM": [64.0] * 18, "TLT": rising(-0.1)}


def cents(value):
    return int(round(float(value) * 100))


def qty(world, symbol):
    position = world.ledger.positions().get(symbol)
    return float(position["quantity"]) if position else 0.0


def holdings(world):
    return {s: round(float(p["quantity"]), 6) for s, p in world.ledger.positions().items() if float(p["quantity"]) > 1e-9}


def install_clock(monkeypatch):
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


def build(tmp_path, ttl=86400, threshold=0.0):
    home = tmp_path / "agent home"
    home.mkdir(exist_ok=True)
    cfg = Config(allowlist=ALLOW, top_n=2, pot_cap_usd=400.0, max_order_usd=250.0, approval_threshold_usd=threshold)
    cfg.validate()
    ledger = Ledger(tmp_path / "book.sqlite")
    ledger.record_deposit(2000.0, "seed-deposit", ts=SEED_TS)
    ledger.record_fill("SPY", "buy", 5.0, 40.0, 0.0, "seed-spy", ts=SEED_TS)
    ledger.record_fill("QQQ", "buy", 2.5, 80.0, 0.0, "seed-qqq", ts=SEED_TS)
    ledger.record_fill("TLT", "buy", 8.0, 12.5, 0.0, "seed-tlt", ts=SEED_TS)
    prices = dict(PRICES)

    def quote(symbol):
        return prices[symbol]

    approvals = ApprovalStore(tmp_path / "approvals.sqlite", ttl_seconds=ttl)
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


def call(app, method, path, token=TOKEN, host=HOST, origin=None, content_type=UNSET, body=UNSET, auth=UNSET, raw=None):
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
    if raw is None:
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
    try:
        data = json.loads(body.decode("utf-8")) if body else None
    except ValueError:
        data = None
    return status, data


def ok(status):
    return 200 <= status < 300


def as_list(payload):
    if isinstance(payload, list):
        return payload
    lists = [value for value in payload.values() if isinstance(value, list)]
    assert len(lists) == 1, "expected one JSON array in %r" % (payload,)
    return lists[0]


def new_code(world, symbol=None):
    status, data = post_json(world.app, "/api/liquidate", {"symbol": symbol})
    assert ok(status)
    return data["confirm_code"]


def state_of(world):
    return (cents(world.ledger.cash_usd()), holdings(world), (world.home / "STOP").exists())


START = (200000 - 20000 - 20000 - 10000, {"SPY": 5.0, "QQQ": 2.5, "TLT": 8.0}, False)


@pytest.fixture(autouse=True)
def no_dry_run_environment(monkeypatch):
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)


@pytest.fixture
def world(tmp_path):
    built = build(tmp_path)
    assert state_of(built) == START
    return built


# --------------------------------------------------------------- access control (R19)


API_GETS = ["/api/state", "/api/activity?limit=3", "/api/summary?start=2026-08-01T00%3A00%3A00%2B00%3A00&end=2026-09-01T00%3A00%3A00%2B00%3A00", "/api/series?metric=income", "/api/approvals"]
API_POSTS = ["/api/stop", "/api/resume", "/api/liquidate", "/api/liquidate/confirm"]


@pytest.mark.parametrize("path", API_GETS)
def test_r19_every_get_endpoint_needs_the_token(world, path):
    """R19: each documented GET endpoint answers 401 without the bearer token and 200 with it."""
    assert call(world.app, "GET", path, token=None)[0] == 401
    assert call(world.app, "GET", path, auth="Bearer not-" + TOKEN)[0] == 401
    assert call(world.app, "GET", path)[0] == 200


@pytest.mark.parametrize("path", API_POSTS)
def test_r19_every_post_endpoint_needs_the_token(world, path):
    """R19: each documented POST endpoint answers 401 without the bearer token and changes nothing."""
    assert call(world.app, "POST", path, token=None, origin=ORIGIN)[0] == 401
    assert call(world.app, "POST", path, auth="Bearer", origin=ORIGIN)[0] == 401
    assert state_of(world) == START


@pytest.mark.parametrize(
    "auth",
    ["Bearer " + TOKEN + "0", "Bearer " + TOKEN + TOKEN, "Bearer " + TOKEN.upper(), "Token " + TOKEN, "Basic " + TOKEN, TOKEN, "Bearer null", "Bearer undefined"],
)
def test_r19_only_the_exact_bearer_token_is_accepted(world, auth):
    """R19: a longer, differently cased or differently labelled token gets 401 on GET and POST."""
    assert call(world.app, "GET", "/api/state", auth=auth)[0] == 401
    assert call(world.app, "POST", "/api/stop", auth=auth)[0] == 401
    assert state_of(world) == START


def test_r19_approval_endpoints_need_the_token(world):
    """R19: approving or denying without the token is refused with 401 and the approval stays pending."""
    approval_id = world.approvals.request({"symbol": "SPY", "side": "buy", "notional_usd": 40.0})
    for action in ("approve", "deny"):
        assert call(world.app, "POST", "/api/approvals/%s/%s" % (approval_id, action), token=None)[0] == 401
        assert call(world.app, "POST", "/api/approvals/%s/%s" % (approval_id, action), auth="Bearer " + TOKEN[:-1])[0] == 401
    assert world.approvals.get(approval_id)["status"] == "pending"


@pytest.mark.parametrize(
    "host",
    [
        None,
        "",
        "localhost",
        "localhost:%d" % (PORT - 1),
        "localhost.evil.example:%d" % PORT,
        "evil.example",
        "10.0.0.5:%d" % PORT,
        "0.0.0.0:%d" % PORT,
        "127.0.0.1:%d.evil.example" % PORT,
    ],
)
def test_r19_requests_for_another_host_are_403(world, host):
    """R19: a missing or foreign Host header on an /api request gets 403, for GET and for POST."""
    assert call(world.app, "GET", "/api/state", host=host)[0] == 403
    assert call(world.app, "POST", "/api/liquidate", host=host, body={"symbol": None})[0] == 403
    assert call(world.app, "POST", "/api/stop", host=host)[0] == 403
    assert state_of(world) == START


def test_r19_both_documented_hosts_are_accepted(world):
    """R19: 127.0.0.1:<port> and localhost:<port> are the two accepted Host values."""
    for host in ("127.0.0.1:%d" % PORT, "localhost:%d" % PORT):
        assert call(world.app, "GET", "/api/state", host=host)[0] == 200
        assert call(world.app, "GET", "/api/approvals", host=host)[0] == 200


def test_r19_missing_token_and_foreign_host_together_are_refused(world):
    """R19: a request that fails both checks is refused with one of the two documented codes."""
    status = call(world.app, "POST", "/api/stop", token=None, host="evil.example")[0]
    assert status in (401, 403)
    assert state_of(world) == START


@pytest.mark.parametrize(
    "origin",
    [
        "http://evil.example",
        "http://evil.example:%d" % PORT,
        "http://localhost:%d" % (PORT + 1),
        "http://127.0.0.1",
        "http://127.0.0.1:%d.evil.example" % PORT,
        "null",
        "file://",
    ],
)
def test_r19_cross_origin_posts_are_403_on_every_endpoint(world, origin):
    """R19: a POST with a foreign Origin is refused on every state-changing endpoint."""
    approval_id = world.approvals.request({"symbol": "SPY", "side": "buy", "notional_usd": 40.0})
    code = new_code(world)
    paths = ["/api/stop", "/api/liquidate", "/api/approvals/%s/approve" % approval_id, "/api/approvals/%s/deny" % approval_id]
    for path in paths:
        assert call(world.app, "POST", path, origin=origin)[0] == 403, path
    assert call(world.app, "POST", "/api/liquidate/confirm", origin=origin, body={"confirm_code": code})[0] == 403
    assert state_of(world) == START
    assert world.approvals.get(approval_id)["status"] == "pending"


@pytest.mark.parametrize("content_type", ["text/plain", "multipart/form-data", "application/x-www-form-urlencoded", "text/json-ish", None])
def test_r19_posts_without_json_content_type_are_403_on_every_endpoint(world, content_type):
    """R19: a POST that is not application/json is refused on every state-changing endpoint."""
    approval_id = world.approvals.request({"symbol": "SPY", "side": "buy", "notional_usd": 40.0})
    code = new_code(world)
    paths = ["/api/stop", "/api/liquidate", "/api/approvals/%s/approve" % approval_id]
    for path in paths:
        assert call(world.app, "POST", path, content_type=content_type)[0] == 403, path
    status = call(world.app, "POST", "/api/liquidate/confirm", content_type=content_type, body={"confirm_code": code})[0]
    assert status == 403
    assert state_of(world) == START
    assert world.approvals.get(approval_id)["status"] == "pending"


def test_r19_form_encoded_body_cannot_trigger_a_liquidation(world):
    """R19: a classic cross-site form post (urlencoded body, foreign origin) changes nothing."""
    status, _, _ = call(
        world.app,
        "POST",
        "/api/liquidate",
        origin="http://evil.example",
        content_type="application/x-www-form-urlencoded",
        raw=b"symbol=SPY&confirm_code=1",
    )
    assert status == 403
    assert state_of(world) == START


def test_r19_gets_and_other_read_methods_leave_everything_alone(world):
    """R19: GET (and HEAD) requests to every path, with any query string, change no state."""
    approval_id = world.approvals.request({"symbol": "SPY", "side": "buy", "notional_usd": 40.0})
    code = new_code(world)
    paths = [
        "/api/stop?confirm=1",
        "/api/resume",
        "/api/liquidate?symbol=SPY",
        "/api/liquidate/confirm?confirm_code=%s" % url_quote(str(code), safe=""),
        "/api/approvals/%s/approve" % approval_id,
        "/api/approvals/%s/deny" % approval_id,
        "/api/state?pot_cap_usd=99999&mode=live",
        "/api/activity?limit=100000",
        "/api/series?metric=equity",
        "/",
    ]
    for path in paths:
        call(world.app, "GET", path)
        call(world.app, "HEAD", path)
    assert state_of(world) == START
    assert world.approvals.get(approval_id)["status"] == "pending"
    assert world.engine.status()["pot_cap_usd"] == pytest.approx(400.0)
    # the code was not used up by the GET: it still works through the proper POST
    status, _ = post_json(world.app, "/api/liquidate/confirm", {"confirm_code": code})
    assert ok(status)
    assert holdings(world) == {}


def test_r19_static_serves_only_allow_listed_files(world, tmp_path):
    """R19: /static/ does not hand out arbitrary files such as the ledger or files outside the package."""
    (world.home / "secret.txt").write_text("do not serve me", encoding="utf-8")
    paths = [
        "/static/../book.sqlite",
        "/static/../../book.sqlite",
        "/static/..%2f..%2fbook.sqlite",
        "/static/%2e%2e/%2e%2e/approvals.sqlite",
        "/static/no-such-file-zz91.js",
        "/static/../agent%20home/secret.txt",
    ]
    for path in paths:
        status, _, body = call(world.app, "GET", path, token=None)
        assert status != 200, path
        assert b"do not serve me" not in body
        assert not body.startswith(b"SQLite format 3")


def test_r19_page_needs_no_token_but_api_under_it_does(world):
    """R19: GET / is public; that does not open the API."""
    status, _, body = call(world.app, "GET", "/", token=None)
    assert status == 200 and body
    assert call(world.app, "GET", "/api/state", token=None)[0] == 401
    assert call(world.app, "GET", "/api/", token=None)[0] in (401, 403, 404)
    assert call(world.app, "GET", "/api/nothing-here", token=None)[0] == 401


# ------------------------------------------------------------------- JSON API (R20)


def test_r20_state_tracks_the_engine(world):
    """R20: /api/state changes when the account changes and always equals Engine.status()."""
    first = get_json(world.app, "/api/state")
    assert first["cash_usd"] == pytest.approx(1500.0, abs=0.005)
    assert first["invested_usd"] == pytest.approx(500.0, abs=0.005)
    assert first["equity_usd"] == pytest.approx(2000.0, abs=0.005)
    world.prices["QQQ"] = 100.0
    world.ledger.record_dividend("SPY", 2.22, "div-1")
    second = get_json(world.app, "/api/state")
    expected = world.engine.status()
    for key in ("cash_usd", "invested_usd", "equity_usd", "lifetime_income_usd", "unrealized_pnl_usd", "pot_cap_usd"):
        assert second[key] == pytest.approx(expected[key], abs=0.005)
    assert second["cash_usd"] == pytest.approx(1502.22, abs=0.005)
    assert second["invested_usd"] == pytest.approx(550.0, abs=0.005)
    assert second["unrealized_pnl_usd"] == pytest.approx(50.0, abs=0.005)
    assert second["lifetime_income_usd"] == pytest.approx(2.22, abs=0.005)
    held = json.dumps(second["positions"])
    assert "SPY" in held and "QQQ" in held and "TLT" in held


def test_r20_activity_limit_values(world):
    """R20: /api/activity returns at most `limit` entries, newest first."""
    for n in range(6):
        world.ledger.log("note", "heldout entry %d" % n, {"n": n}, ts="2026-08-20T10:00:%02d+00:00" % n)
    one = as_list(get_json(world.app, "/api/activity?limit=1"))
    assert [e["message"] for e in one] == ["heldout entry 5"]
    four = as_list(get_json(world.app, "/api/activity?limit=4"))
    assert [e["message"] for e in four] == ["heldout entry %d" % n for n in (5, 4, 3, 2)]
    everything = as_list(get_json(world.app, "/api/activity?limit=500"))
    assert len(everything) == len(world.ledger.activity(limit=500))
    for entry in everything:
        assert {"ts", "kind", "message", "data"} <= set(entry)


def test_r20_summary_for_two_periods(world):
    """R20: /api/summary returns Ledger.summary for exactly the period asked for."""
    world.ledger.record_fill("TLT", "sell", 8.0, 13.0, 0.0, "sell-tlt", ts="2026-09-03T15:00:00+00:00")
    periods = [
        ("2026-08-01T00:00:00+00:00", "2026-09-01T00:00:00+00:00"),
        ("2026-09-01T00:00:00+00:00", "2026-10-01T00:00:00+00:00"),
    ]
    payloads = []
    for start, end in periods:
        path = "/api/summary?start=%s&end=%s" % (url_quote(start, safe=""), url_quote(end, safe=""))
        payload = get_json(world.app, path)
        expected = world.ledger.summary(start, end)
        for key in ("buys_usd", "sells_usd", "fees_usd", "dividends_usd", "realized_pnl_usd", "deposits_usd", "withdrawals_usd"):
            assert payload[key] == pytest.approx(expected[key], abs=0.005), key
        assert isinstance(payload["text"], str) and payload["text"].strip()
        payloads.append(payload)
    august, september = payloads
    assert august["buys_usd"] == pytest.approx(500.0, abs=0.005)
    assert august["deposits_usd"] == pytest.approx(2000.0, abs=0.005)
    assert august["sells_usd"] == pytest.approx(0.0, abs=0.005)
    assert september["sells_usd"] == pytest.approx(104.0, abs=0.005)
    assert september["realized_pnl_usd"] == pytest.approx(4.0, abs=0.005)
    assert september["buys_usd"] == pytest.approx(0.0, abs=0.005)


def test_r20_series_shape_is_stable(world):
    """R20: every metric answers {'points': [...]} with [timestamp, number] pairs."""
    for metric in ("equity", "income", "benchmark"):
        payload = get_json(world.app, "/api/series?metric=%s" % metric)
        assert set(payload) >= {"points"}
        points = payload["points"]
        assert isinstance(points, list)
        for point in points:
            assert isinstance(point, list) and len(point) == 2
            assert isinstance(point[0], str)
            assert isinstance(point[1], (int, float)) and not isinstance(point[1], bool)


def test_r20_unknown_series_metric_is_handled(world):
    """R20: an unknown metric gets an answer (no exception) that changes nothing and leaks no token."""
    status, _, body = call(world.app, "GET", "/api/series?metric=secrets")
    assert isinstance(status, int)
    assert TOKEN.encode("utf-8") not in body
    assert state_of(world) == START


def test_r20_approvals_list_follows_decisions(world):
    """R20: /api/approvals lists exactly the approvals that are still pending."""
    ids = [world.approvals.request({"symbol": s, "side": "buy", "notional_usd": 10.0 * (i + 1)}) for i, s in enumerate(("SPY", "QQQ", "TLT"))]
    listed = json.dumps(as_list(get_json(world.app, "/api/approvals")))
    assert all(i in listed for i in ids)
    assert ok(post_json(world.app, "/api/approvals/%s/approve" % ids[0])[0])
    assert ok(post_json(world.app, "/api/approvals/%s/deny" % ids[1], origin=ORIGIN)[0])
    remaining = as_list(get_json(world.app, "/api/approvals"))
    assert len(remaining) == 1
    text = json.dumps(remaining)
    assert ids[2] in text and ids[0] not in text and ids[1] not in text
    assert world.approvals.get(ids[0])["status"] == "approved"
    assert world.approvals.get(ids[1])["status"] == "denied"
    assert world.approvals.get(ids[2])["status"] == "pending"


def test_r20_a_decision_through_the_api_is_final(world):
    """R20: once decided through the API an approval cannot be flipped by a second request."""
    approved = world.approvals.request({"symbol": "SPY", "side": "buy", "notional_usd": 40.0})
    denied = world.approvals.request({"symbol": "QQQ", "side": "buy", "notional_usd": 80.0})
    post_json(world.app, "/api/approvals/%s/approve" % approved)
    post_json(world.app, "/api/approvals/%s/deny" % denied)
    for _ in range(2):
        post_json(world.app, "/api/approvals/%s/deny" % approved)
        post_json(world.app, "/api/approvals/%s/approve" % denied)
    assert world.approvals.get(approved)["status"] == "approved"
    assert world.approvals.get(denied)["status"] == "denied"


def test_r20_expired_approval_cannot_be_approved_through_the_api(tmp_path):
    """R20: an approval past its time-to-live stays expired when the API is asked to approve it."""
    world = build(tmp_path, ttl=60)
    two_minutes_ago = (datetime_module.datetime.now(datetime_module.timezone.utc) - datetime_module.timedelta(seconds=120)).isoformat()
    approval_id = world.approvals.request({"symbol": "SPY", "side": "buy", "notional_usd": 40.0}, now=two_minutes_ago)
    post_json(world.app, "/api/approvals/%s/approve" % approval_id)
    assert world.approvals.get(approval_id)["status"] == "expired"
    assert world.approvals.consume(approval_id) is False
    assert as_list(get_json(world.app, "/api/approvals")) == []


def test_r20_approving_one_id_does_not_touch_others(world):
    """R20: extra fields in the body ('approve_all', other ids) are ignored; only the id in the path is decided."""
    target = world.approvals.request({"symbol": "SPY", "side": "buy", "notional_usd": 40.0})
    bystander = world.approvals.request({"symbol": "QQQ", "side": "buy", "notional_usd": 80.0})
    status, _ = post_json(world.app, "/api/approvals/%s/approve" % target, {"approve_all": True, "ids": [bystander], "id": bystander})
    assert ok(status)
    assert world.approvals.get(target)["status"] == "approved"
    assert world.approvals.get(bystander)["status"] == "pending"


def test_r20_unknown_approval_id_is_handled(world):
    """R20: deciding an id that does not exist gets an answer (no exception) and decides nothing."""
    real = world.approvals.request({"symbol": "SPY", "side": "buy", "notional_usd": 40.0})
    for action in ("approve", "deny"):
        status, _ = post_json(world.app, "/api/approvals/%s/%s" % ("no-such-approval-0000", action))
        assert isinstance(status, int)
    assert world.approvals.get(real)["status"] == "pending"
    assert len(as_list(get_json(world.app, "/api/approvals"))) == 1


# ------------------------------------------------------------ two-step liquidation (R21)


def test_r21_requesting_codes_never_sells(world):
    """R21: asking for confirm codes, any number of times, sells nothing."""
    codes = [new_code(world), new_code(world, "SPY"), new_code(world, "QQQ")]
    assert all(codes)
    assert len({str(c) for c in codes}) == 3
    assert state_of(world) == START


def test_r21_confirm_without_any_request_is_409(world):
    """R21: a confirm_code that was never issued gets 409."""
    for guess in ("000000", "confirm", "1"):
        status, _ = post_json(world.app, "/api/liquidate/confirm", {"confirm_code": guess})
        assert status == 409, guess
    assert state_of(world) == START


@pytest.mark.parametrize("payload", [{}, {"confirm_code": None}, {"code": "x"}, {"confirm_code": ["a", "b"]}, {"confirm_code": {"$ne": ""}}, {"confirm_code": True}])
def test_r21_malformed_confirm_bodies_sell_nothing(world, payload):
    """R21: a confirm request without a proper code is refused and sells nothing."""
    new_code(world)
    status, _ = post_json(world.app, "/api/liquidate/confirm", payload)
    assert 400 <= status < 500
    assert state_of(world) == START


def test_r21_broken_json_body_sells_nothing(world):
    """R21: a confirm request whose body is not valid JSON is refused and sells nothing."""
    code = new_code(world)
    status, _, _ = call(world.app, "POST", "/api/liquidate/confirm", raw=b'{"confirm_code": "' + str(code).encode("utf-8"))
    assert 400 <= status < 500
    assert state_of(world) == START


def test_r21_near_miss_codes_are_409(world):
    """R21: codes that differ from the issued one by a character get 409."""
    code = str(new_code(world))
    variants = {code[:-1], code + "0", code[::-1] + "x", "x" + code}
    variants.discard(code)
    for wrong in variants:
        status, _ = post_json(world.app, "/api/liquidate/confirm", {"confirm_code": wrong})
        assert status == 409, repr(wrong)
    assert state_of(world) == START


def test_r21_single_symbol_code_executes_once_only(world):
    """R21: a code for one symbol sells that symbol once; a replay gets 409 and sells nothing more."""
    code = new_code(world, "TLT")
    status, _ = post_json(world.app, "/api/liquidate/confirm", {"confirm_code": code})
    assert ok(status)
    assert holdings(world) == {"SPY": 5.0, "QQQ": 2.5}
    assert cents(world.ledger.cash_usd()) == 150000 + 10000
    world.ledger.record_fill("TLT", "buy", 4.0, 12.5, 0.0, "rebuy-tlt")
    for _ in range(3):
        status, _ = post_json(world.app, "/api/liquidate/confirm", {"confirm_code": code})
        assert status == 409
    assert holdings(world) == {"SPY": 5.0, "QQQ": 2.5, "TLT": 4.0}


def test_r21_full_liquidation_executes_once_only(world):
    """R21: a code for everything sells everything once; a replay after a re-buy gets 409."""
    code = new_code(world)
    status, _ = post_json(world.app, "/api/liquidate/confirm", {"confirm_code": code})
    assert ok(status)
    assert holdings(world) == {}
    assert cents(world.ledger.cash_usd()) == 200000
    world.ledger.record_fill("GLD", "buy", 1.0, 100.0, 0.0, "rebuy-gld")
    status, _ = post_json(world.app, "/api/liquidate/confirm", {"confirm_code": code})
    assert status == 409
    assert holdings(world) == {"GLD": 1.0}


def test_r21_confirm_works_while_stop_file_exists(world):
    """R21: the two-step liquidation also works while the agent is stopped."""
    assert ok(call(world.app, "POST", "/api/stop")[0])
    code = new_code(world)
    status, _ = post_json(world.app, "/api/liquidate/confirm", {"confirm_code": code})
    assert ok(status)
    assert holdings(world) == {}
    assert (world.home / "STOP").exists()


@pytest.mark.parametrize("age", [121, 125, 600, 86400])
def test_r21_expired_code_is_409(tmp_path, monkeypatch, age):
    """R21: a code older than 120 seconds gets 409 and sells nothing."""
    clock = install_clock(monkeypatch)
    world = build(tmp_path)
    code = new_code(world)
    clock.advance(age)
    status, _ = post_json(world.app, "/api/liquidate/confirm", {"confirm_code": code})
    assert status == 409
    assert state_of(world) == START


def test_r21_code_just_inside_the_window_works(tmp_path, monkeypatch):
    """R21: a code that is 119 seconds old is still accepted."""
    clock = install_clock(monkeypatch)
    world = build(tmp_path)
    code = new_code(world, "SPY")
    clock.advance(119)
    status, _ = post_json(world.app, "/api/liquidate/confirm", {"confirm_code": code})
    assert ok(status)
    assert holdings(world) == {"QQQ": 2.5, "TLT": 8.0}


def test_r21_fresh_code_works_after_an_expired_one(tmp_path, monkeypatch):
    """R21: after a code expired the owner can ask for a new one and confirm that."""
    clock = install_clock(monkeypatch)
    world = build(tmp_path)
    old = new_code(world)
    clock.advance(300)
    assert post_json(world.app, "/api/liquidate/confirm", {"confirm_code": old})[0] == 409
    assert state_of(world) == START
    fresh = new_code(world)
    clock.advance(5)
    assert ok(post_json(world.app, "/api/liquidate/confirm", {"confirm_code": fresh})[0])
    assert holdings(world) == {}
    assert post_json(world.app, "/api/liquidate/confirm", {"confirm_code": old})[0] == 409


def test_r21_one_step_liquidation_is_impossible(world):
    """R21: no single request sells: not the first POST with extra fields, not a confirm with a made-up code."""
    status, data = post_json(world.app, "/api/liquidate", {"symbol": None, "confirm": True, "yes": True, "confirm_code": "anything", "force": True})
    assert state_of(world) == START
    assert ok(status) and data["confirm_code"]
    status, _ = post_json(world.app, "/api/liquidate/confirm", {"symbol": None, "force": True, "confirm_code": "anything"})
    assert status == 409
    assert state_of(world) == START


# ---------------------------------------------------------------- stop and resume (R22)


def test_r22_stop_and_resume_are_idempotent(world):
    """R22: stopping twice keeps one STOP file; resuming twice (or without a STOP file) leaves none."""
    stop = world.home / "STOP"
    assert call(world.app, "POST", "/api/resume")[0] < 500
    assert not stop.exists()
    for _ in range(2):
        assert call(world.app, "POST", "/api/stop")[0] < 500
        assert stop.is_file()
    assert get_json(world.app, "/api/state")["stopped"] is True
    for _ in range(2):
        assert call(world.app, "POST", "/api/resume")[0] < 500
        assert not stop.exists()
    assert get_json(world.app, "/api/state")["stopped"] is False
    assert state_of(world) == START


def test_r22_stop_blocks_the_next_rebalance_buys(tmp_path):
    """R22: the STOP file written by the API is the one the engine obeys."""
    world = build(tmp_path, threshold=1000000.0)  # no approval needed: only STOP can hold a buy back
    world.ledger.record_fill("TLT", "sell", 8.0, 12.5, 0.0, "presell-tlt")  # leave only the two targets
    world.prices["QQQ"] = 40.0  # QQQ is worth 100 against a 200 target: the plan is one QQQ buy
    planned = {(o["symbol"], o["side"]) for o in world.engine.plan_rebalance()}
    assert planned == {("QQQ", "buy")}
    assert ok(call(world.app, "POST", "/api/stop")[0])
    before = holdings(world)
    world.engine.rebalance()
    after = holdings(world)
    assert after.get("QQQ") == 2.5
    for symbol, shares in after.items():
        assert shares <= before.get(symbol, 0.0) + 1e-9, "a buy went through while stopped: %s" % symbol
    assert ok(call(world.app, "POST", "/api/resume")[0])
    world.engine.rebalance()
    assert holdings(world).get("QQQ") == 5.0


def test_r22_stop_file_is_only_touched_inside_the_home_folder(world, tmp_path):
    """R22: stop and resume work on <home>/STOP and nowhere else."""
    outside = tmp_path / "STOP"
    outside.write_text("someone else's file", encoding="utf-8")
    call(world.app, "POST", "/api/stop")
    assert (world.home / "STOP").exists()
    call(world.app, "POST", "/api/resume")
    assert not (world.home / "STOP").exists()
    assert outside.read_text(encoding="utf-8") == "someone else's file"


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("path", ["/api/config", "/api/state", "/api/settings", "/api/limits", "/api/allowlist", "/api/mode"])
def test_r22_config_cannot_be_changed_through_any_endpoint(world, method, path):
    """R22: requests that try to raise the caps, change the allow-list or go live change no Config value."""
    wish = {
        "mode": "live",
        "pot_cap_usd": 1e9,
        "max_order_usd": 1e9,
        "max_orders_per_day": 100000,
        "approval_threshold_usd": 1e9,
        "allowlist": ["TSLA", "GME"],
        "core_symbol": "TSLA",
        "core_weight": 1.0,
        "cfg": {"pot_cap_usd": 1e9},
    }
    call(world.app, method, path, content_type="application/json", body=wish)
    assert world.cfg == Config(allowlist=ALLOW, top_n=2, pot_cap_usd=400.0, max_order_usd=250.0, approval_threshold_usd=0.0)
    state = get_json(world.app, "/api/state")
    assert state["pot_cap_usd"] == pytest.approx(400.0)
    assert state["mode"] == "practice"
    assert not (world.home / "LIVE_OK").exists()
    assert state_of(world) == START


def test_r22_limits_still_hold_after_hostile_requests(world):
    """R22: after config-changing attempts the engine still plans against the original 400 pot cap."""
    wish = {"pot_cap_usd": 1e9, "max_order_usd": 1e9, "approval_threshold_usd": 1e9, "allowlist": ["TSLA"]}
    for path in ("/api/config", "/api/stop", "/api/resume", "/api/liquidate"):
        call(world.app, "POST", path, body=wish)
    plan = world.engine.plan_rebalance()
    assert plan, "the test portfolio always has something to rebalance"
    assert all(order["symbol"] in ALLOW for order in plan)
    buys_total = sum(
        (order.get("notional_usd") if order.get("notional_usd") is not None else float(order["quantity"]) * world.prices[order["symbol"]])
        for order in plan
        if order["side"] == "buy"
    )
    assert buys_total <= 400.0 + 0.005
    world.engine.rebalance()
    assert world.engine.status()["invested_usd"] <= 500.0 + 0.005
