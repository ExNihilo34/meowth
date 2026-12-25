import json
import time

import pytest

from meowth.config import Config
from meowth.dashboard import DashboardApp, DashboardServer

try:  # works with every pytest import mode
    from .conftest import SYMBOLS
except ImportError:
    from conftest import SYMBOLS

TOKEN = "test-token-abcdef"
PORT = 8123
AUTH = {"Authorization": f"Bearer {TOKEN}", "Host": f"127.0.0.1:{PORT}"}
JSON = {**AUTH, "Content-Type": "application/json", "Origin": f"http://127.0.0.1:{PORT}"}


@pytest.fixture
def app(make_engine, ledger, approvals, real_orders):
    engine = make_engine(Config(allowlist=SYMBOLS, core_symbol="AAA", approval_threshold_usd=1e9))
    engine.rebalance("2026-03-02T15:30:00+00:00")
    return DashboardApp(engine, ledger, approvals, TOKEN, PORT)


def get(app, path, headers=AUTH):
    status, _headers, body = app.handle("GET", path, headers)
    return status, json.loads(body)


def post(app, path, payload=None, headers=JSON):
    status, _headers, body = app.handle("POST", path, headers, json.dumps(payload if payload is not None else {}).encode())
    return status, json.loads(body)


def test_page_and_static_files_need_no_token(app):
    status, headers, body = app.handle("GET", "/", {})
    assert status == 200 and headers["Content-Type"].startswith("text/html") and b"Meowth" in body
    assert "default-src 'none'" in headers["Content-Security-Policy"]
    for name in ("app.js", "app.css", "vendor/uPlot.iife.min.js", "vendor/uPlot.min.css"):
        assert app.handle("GET", f"/static/{name}", {})[0] == 200
    for name in ("../config.py", "..%2Fconfig.py", "nope.js", "../../config.toml"):
        assert app.handle("GET", f"/static/{name}", {})[0] == 404
    assert app.handle("POST", "/", {})[0] == 405


def test_api_needs_token_and_local_host(app):
    assert get(app, "/api/state", {})[0] == 401
    assert get(app, "/api/state", {"Host": f"127.0.0.1:{PORT}"})[0] == 401
    assert get(app, "/api/state", {**AUTH, "Authorization": "Bearer wrong"})[0] == 401
    assert get(app, "/api/state", {**AUTH, "Host": "evil.example:8123"})[0] == 403
    assert get(app, "/api/state", {**AUTH, "Host": "127.0.0.1:9999"})[0] == 403
    assert get(app, "/api/state", {"authorization": f"Bearer {TOKEN}", "host": f"localhost:{PORT}"})[0] == 200


def test_post_needs_json_and_same_origin(app):
    assert post(app, "/api/stop", headers={**JSON, "Origin": "http://evil.example"})[0] == 403
    assert post(app, "/api/stop", headers={**AUTH, "Content-Type": "text/plain"})[0] == 403
    assert post(app, "/api/stop", headers=AUTH)[0] == 403
    assert not app.engine.stopped()
    assert post(app, "/api/stop", headers={**AUTH, "Content-Type": "application/json; charset=utf-8"})[0] == 200
    assert post(app, "/api/resume", headers={**JSON, "Origin": f"http://localhost:{PORT}"})[0] == 200


def test_state_activity_summary_series_approvals_shapes(app, ledger, approvals):
    status, state = get(app, "/api/state")
    assert status == 200 and state["mode"] == "practice" and state["cash_usd"] == pytest.approx(ledger.cash_usd())
    assert set(state["positions"]) == {"AAA", "BBB", "CCC"} and state["pending_approvals"] == []
    assert state["core_weight"] == 0.0 and state["core_symbol"] == "AAA"
    status, activity = get(app, "/api/activity?limit=2")
    assert status == 200 and len(activity) == 2 and set(activity[0]) == {"ts", "kind", "message", "data"}
    assert all(row["kind"] == "fill" for row in get(app, "/api/activity?kind=fill")[1])
    status, summary = get(app, "/api/summary?start=2026-03-01&end=2026-03-31")
    assert status == 200 and summary["fills"] == 3 and summary["text"]
    assert get(app, "/api/summary?start=2026-03-01")[0] == 400
    app.engine.write_snapshot("2026-03-02T21:00:00+00:00")
    for metric in ("equity", "income", "benchmark"):
        status, series = get(app, f"/api/series?metric={metric}")
        assert status == 200 and len(series["points"]) == 1 and len(series["points"][0]) == 2
    assert get(app, "/api/series?metric=volume")[0] == 400 and get(app, "/api/nothing")[0] == 404
    approval_id = approvals.request({"symbol": "AAA", "side": "buy", "notional_usd": 5.0})
    status, pending = get(app, "/api/approvals")
    assert status == 200 and [item["id"] for item in pending] == [approval_id]


def test_get_never_changes_state(app, ledger, approvals):
    approval_id = approvals.request({"symbol": "AAA", "side": "buy"})
    before = (len(ledger.activity(limit=1000)), ledger.cash_usd(), app.engine.stopped())
    for path in ("/api/state", "/api/activity", "/api/approvals", "/api/series?metric=equity", "/api/stop",
                 f"/api/approvals/{approval_id}/approve", "/api/liquidate", "/api/liquidate/confirm", "/api/resume"):
        get(app, path)
    assert (len(ledger.activity(limit=1000)), ledger.cash_usd(), app.engine.stopped()) == before
    assert approvals.get(approval_id)["status"] == "pending"


def test_approve_and_deny_through_post(app, approvals):
    yes = approvals.request({"symbol": "AAA", "side": "buy"})
    no = approvals.request({"symbol": "BBB", "side": "buy"})
    assert post(app, f"/api/approvals/{yes}/approve") == (200, {"ok": True, "id": yes, "status": "approved"})
    assert post(app, f"/api/approvals/{no}/deny")[1]["status"] == "denied"
    assert approvals.get(yes)["status"] == "approved" and approvals.get(no)["status"] == "denied"
    assert post(app, f"/api/approvals/{yes}/deny")[0] == 409
    assert post(app, "/api/approvals/unknown/approve")[0] == 404


def test_stop_and_resume_touch_only_the_stop_file(app):
    cfg_before = app.engine.cfg
    assert post(app, "/api/stop")[1]["stopped"] is True and app.engine.stop_file.exists()
    assert get(app, "/api/state")[1]["stopped"] is True
    assert post(app, "/api/resume")[1]["stopped"] is False and not app.engine.stop_file.exists()
    for path in ("/api/config", "/api/state", "/api/settings"):
        assert post(app, path, {"pot_cap_usd": 1e9, "mode": "live"})[0] == 404
    assert app.engine.cfg == cfg_before == Config(allowlist=SYMBOLS, core_symbol="AAA", approval_threshold_usd=1e9)


def test_liquidate_needs_two_steps(app, ledger):
    status, first = post(app, "/api/liquidate", {"symbol": "AAA"})
    assert status == 200 and first["confirm_code"] and "AAA" in ledger.positions()
    assert post(app, "/api/liquidate/confirm", {"confirm_code": "wrong"})[0] == 409
    assert "AAA" in ledger.positions()
    status, done = post(app, "/api/liquidate/confirm", {"confirm_code": first["confirm_code"]})
    assert status == 200 and [item["symbol"] for item in done["sold"]] == ["AAA"]
    assert set(ledger.positions()) == {"BBB", "CCC"}
    assert post(app, "/api/liquidate/confirm", {"confirm_code": first["confirm_code"]})[0] == 409  # reused
    assert set(ledger.positions()) == {"BBB", "CCC"}
    everything = post(app, "/api/liquidate", {"symbol": None})[1]["confirm_code"]
    assert post(app, "/api/liquidate/confirm", {"confirm_code": everything})[0] == 200 and ledger.positions() == {}
    assert post(app, "/api/liquidate", {})[0] == 400 and post(app, "/api/liquidate/confirm", {})[0] == 409


@pytest.mark.parametrize("clock", ["time", "monotonic"])
def test_confirm_code_expires_after_120_seconds(app, ledger, monkeypatch, clock):
    code = post(app, "/api/liquidate", {"symbol": None})[1]["confirm_code"]
    real = getattr(time, clock)
    monkeypatch.setattr(time, clock, lambda: real() + 121)
    assert post(app, "/api/liquidate/confirm", {"confirm_code": code})[0] == 409
    assert set(ledger.positions()) == {"AAA", "BBB", "CCC"}


def test_bad_requests(app):
    status, _headers, _body = app.handle("POST", "/api/stop", JSON, b"{not json")
    assert status == 400
    assert app.handle("DELETE", "/api/state", AUTH)[0] == 405
    assert app.handle("POST", "/api/stop", JSON, b"x" * 70000)[0] == 413
    assert get(app, "/api/activity?limit=abc")[0] == 400
    with pytest.raises(ValueError):
        DashboardApp(app.engine, app.ledger, app.approvals, "short", PORT)


def test_server_binds_loopback_only_and_serves(app):
    import urllib.request
    import threading

    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # this PC itself: never through a proxy
    server = DashboardServer(0, app)
    try:
        assert server.server_address[0] == "127.0.0.1" and DashboardServer.allow_reuse_address is False
        app.port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        with direct.open(base + "/", timeout=5) as response:
            assert response.status == 200 and b"Meowth" in response.read()
        request = urllib.request.Request(base + "/api/state", headers={"Authorization": f"Bearer {TOKEN}"})
        with direct.open(request, timeout=5) as response:
            assert json.loads(response.read())["mode"] == "practice"
        with pytest.raises(OSError):
            DashboardServer(server.server_port)  # the port is never shared
    finally:
        server.shutdown()
        server.server_close()
