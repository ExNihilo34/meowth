import pytest

from meowth.broker import RobinhoodBroker
from meowth.config import Config
from meowth.strategy import blend_with_core, momentum_trend_targets

try:  # works with every pytest import mode
    from .conftest import SYMBOLS, SpyBroker, default_closes, falling
except ImportError:
    from conftest import SYMBOLS, SpyBroker, default_closes, falling

NO_APPROVAL = dict(allowlist=SYMBOLS, core_symbol="AAA", approval_threshold_usd=1e9)
NOW = "2026-03-02T15:30:00+00:00"


def approve_all(approvals):
    for item in approvals.pending(NOW):
        assert approvals.approve(item["id"], by="owner", now=NOW)


def test_plan_sizes_from_min_of_cap_and_equity(make_engine, real_orders):
    engine = make_engine(Config(**NO_APPROVAL, pot_cap_usd=240.0), deposit=1000.0)
    plan = engine.plan_rebalance()
    assert [(o["symbol"], o["side"]) for o in plan] == [("AAA", "buy"), ("BBB", "buy"), ("CCC", "buy")]
    assert all(o["notional_usd"] == pytest.approx(80.0) for o in plan)
    small = make_engine(Config(**NO_APPROVAL, pot_cap_usd=1e6), deposit=0)  # the same ledger: equity 1000
    assert all(o["notional_usd"] == pytest.approx(1000 / 3) for o in small.plan_rebalance())


def test_plan_lists_sells_first_and_skips_small_differences(make_engine, real_orders, ledger):
    engine = make_engine(Config(**NO_APPROVAL, min_trade_usd=5.0))
    ledger.record_fill("DDD", "buy", 10, 10.0, 0.0, "seed-ddd")   # 100 in a fund that is no target
    ledger.record_fill("AAA", "buy", 0.97, 100.0, 0.0, "seed-aaa")  # 97 of a 100 target: 3 short, skipped
    plan = engine.plan_rebalance()
    assert [(o["symbol"], o["side"]) for o in plan] == [("DDD", "sell"), ("BBB", "buy"), ("CCC", "buy")]
    assert plan[0]["quantity"] == pytest.approx(10.0) and plan[0]["notional_usd"] == pytest.approx(100.0)
    exact = make_engine(Config(**NO_APPROVAL, min_trade_usd=3.0), deposit=0)
    assert ("AAA", "buy") in [(o["symbol"], o["side"]) for o in exact.plan_rebalance()]


def test_plan_uses_blended_core_weights(make_engine, real_orders):
    plain = make_engine(Config(allowlist=SYMBOLS, core_symbol="DDD", core_weight=0.0, approval_threshold_usd=1e9))
    expected = momentum_trend_targets(default_closes(), 3, 10)
    assert plain.target_weights() == blend_with_core(expected, "DDD", 0.0)
    assert {o["symbol"] for o in plain.plan_rebalance()} == {"AAA", "BBB", "CCC"}
    core = make_engine(Config(allowlist=SYMBOLS, core_symbol="DDD", core_weight=1.0, approval_threshold_usd=1e9), deposit=0)
    plan = core.plan_rebalance()
    assert [(o["symbol"], o["side"], pytest.approx(o["notional_usd"])) for o in plan] == [("DDD", "buy", 300.0)]
    half = make_engine(Config(allowlist=SYMBOLS, core_symbol="AAA", core_weight=0.4, approval_threshold_usd=1e9), deposit=0)
    weights = half.target_weights()
    assert weights["AAA"] == pytest.approx(0.4 + 0.6 / 3) and sum(weights.values()) == pytest.approx(1.0)


def test_rebalance_without_approval_fills_and_never_repeats(make_engine, real_orders, ledger):
    engine = make_engine(Config(**NO_APPROVAL))
    first = engine.rebalance(NOW)
    assert [r["status"] for r in first] == ["filled"] * 3
    assert ledger.cash_usd() == pytest.approx(0.0, abs=0.01)
    assert set(ledger.positions()) == {"AAA", "BBB", "CCC"}
    assert engine.rebalance(NOW) == [] and ledger.orders_today("2026-03-02") == 3


def test_approval_flow_one_request_per_order_then_submit_once(make_engine, real_orders, approvals):
    spy = SpyBroker()
    engine = make_engine(broker=spy)  # threshold 0: every order needs approval
    first = engine.rebalance(NOW)
    assert [r["status"] for r in first] == ["pending_approval"] * 3 and spy.calls == []
    assert len(approvals.pending(NOW)) == 3
    engine.rebalance(NOW)
    assert len(approvals.pending(NOW)) == 3  # no duplicates
    approve_all(approvals)
    engine.rebalance(NOW)
    assert sorted(call["symbol"] for call in spy.calls) == ["AAA", "BBB", "CCC"]
    assert all(call["notional_usd"] == pytest.approx(100.0) for call in spy.calls)
    engine.rebalance(NOW)
    engine.rebalance(NOW)
    assert len(spy.calls) == 3 and approvals.pending(NOW) == []  # same (date, symbol, side) is never sent twice


def test_denied_order_is_not_sent_or_asked_again_that_day(make_engine, real_orders, approvals):
    spy = SpyBroker()
    engine = make_engine(broker=spy)
    engine.rebalance(NOW)
    for item in approvals.pending(NOW):
        approvals.deny(item["id"], by="owner", now=NOW)
    assert [r["status"] for r in engine.rebalance(NOW)] == ["denied"] * 3
    assert spy.calls == [] and approvals.pending(NOW) == []


def test_refused_orders_are_logged_and_skipped(make_engine, real_orders, ledger):
    spy = SpyBroker()
    engine = make_engine(Config(**NO_APPROVAL, max_order_usd=50.0), broker=spy)
    results = engine.rebalance(NOW)
    assert [r["status"] for r in results] == ["refused"] * 3 and spy.calls == []
    assert len(ledger.activity(kind="refused")) == 3 and "max_order_usd" in results[0]["reason"]


def test_daily_limit_stops_the_run(make_engine, real_orders):
    spy = SpyBroker()
    engine = make_engine(Config(**NO_APPROVAL, max_orders_per_day=2), broker=spy)
    results = engine.rebalance(NOW)
    assert len(spy.calls) == 2 and results[2]["status"] == "refused"
    engine.rebalance(NOW)
    assert len(spy.calls) == 2


def test_stop_file_blocks_buys_but_liquidate_still_sells(make_engine, real_orders, ledger):
    engine = make_engine(Config(**NO_APPROVAL))
    engine.rebalance(NOW)
    engine.stop_file.write_text("stop", encoding="utf-8")
    ledger.record_deposit(300.0, "more")
    blocked = make_engine(Config(**NO_APPROVAL, pot_cap_usd=600.0), deposit=0)
    next_day = blocked.rebalance("2026-03-03T15:30:00+00:00")
    assert len(next_day) == 3 and all(r["status"] == "refused" and "STOP" in r["reason"] for r in next_day)
    sold = blocked.liquidate("AAA")
    assert [r["symbol"] for r in sold] == ["AAA"] and set(ledger.positions()) == {"BBB", "CCC"}
    assert blocked.liquidate("ZZZ") == []
    blocked.liquidate()
    assert ledger.positions() == {} and ledger.cash_usd() == pytest.approx(600.0, abs=0.01)


def test_liquidate_ignores_approvals_and_the_daily_count(make_engine, real_orders, ledger, approvals):
    engine = make_engine(Config(**NO_APPROVAL))
    engine.rebalance(NOW)
    strict = make_engine(Config(allowlist=SYMBOLS, core_symbol="AAA", max_orders_per_day=0), deposit=0)
    assert len(strict.liquidate()) == 3 and ledger.positions() == {} and approvals.pending() == []


@pytest.mark.parametrize("use_env", [False, True])
def test_dry_run_logs_every_intended_order_and_sends_nothing(make_engine, ledger, approvals, monkeypatch, use_env):
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    if use_env:
        monkeypatch.setenv("DRY_RUN", "1")
    else:
        monkeypatch.delenv("DRY_RUN", raising=False)
    spy = SpyBroker()
    engine = make_engine(broker=spy, dry_run=not use_env)
    results = engine.rebalance(NOW)
    assert [r["status"] for r in results] == ["dry_run"] * 3 and spy.calls == []
    logged = [row for row in ledger.activity() if row["data"].get("dry_run") is True]
    assert sorted(row["data"]["symbol"] for row in logged) == ["AAA", "BBB", "CCC"]
    assert ledger.cash_usd() == 300.0 and ledger.positions() == {} and approvals.pending() == []
    assert engine.liquidate() == [] and engine.status()["dry_run"] is True


def test_prices_unreadable_means_no_order_and_a_logged_reason(make_engine, real_orders, ledger):
    def broken():
        raise RuntimeError("feed down")

    spy = SpyBroker()
    engine = make_engine(Config(**NO_APPROVAL), broker=spy)
    engine.month_end_closes = broken
    assert engine.rebalance(NOW) == [] and spy.calls == []
    assert "feed down" in ledger.activity(kind="error")[0]["message"]
    missing_quote = make_engine(Config(**NO_APPROVAL), broker=spy, prices={"AAA": 100.0, "BBB": float("nan"), "CCC": 20.0}, deposit=0)
    assert missing_quote.rebalance(NOW) == [] and spy.calls == []


def test_status_matches_ledger_and_quotes(make_engine, real_orders, ledger, approvals):
    engine = make_engine(Config(**NO_APPROVAL))
    engine.rebalance(NOW)
    engine.price_table["AAA"] = 110.0
    status = engine.status()
    for key in ("mode", "cash_usd", "invested_usd", "equity_usd", "lifetime_income_usd", "unrealized_pnl_usd",
                "positions", "pending_approvals", "stopped", "pot_cap_usd"):
        assert key in status
    assert status["mode"] == "practice" and status["stopped"] is False and status["pot_cap_usd"] == 300.0
    assert status["positions"] == ledger.positions()
    assert status["invested_usd"] == pytest.approx(310.0, abs=0.01)
    assert status["equity_usd"] == pytest.approx(ledger.equity_usd(engine.price_table), abs=1e-6)
    assert status["unrealized_pnl_usd"] == pytest.approx(10.0, abs=0.01)
    assert status["lifetime_income_usd"] == ledger.lifetime_income_usd() == 0.0
    assert status["pending_approvals"] == 0 and len(status["pending_approvals"]) == 0
    approvals.request({"symbol": "AAA", "side": "buy"})
    assert engine.status()["pending_approvals"] == 1 == len(engine.status()["pending_approvals"])
    assert status["core_symbol"] == "AAA" and status["core_weight"] == 0.0


def test_only_all_cash_targets_sell_everything(make_engine, real_orders, ledger):
    engine = make_engine(Config(**NO_APPROVAL))
    engine.rebalance(NOW)
    bearish = {symbol: falling(10.0) for symbol in SYMBOLS}
    engine.month_end_closes = lambda: bearish
    results = engine.rebalance("2026-04-01T15:00:00+00:00")
    assert [r["side"] for r in results] == ["sell"] * 3 and ledger.positions() == {}


# ---------------------------------------------------------------- live gate


class FakeTools:
    def __init__(self, agentic=True):
        self.calls = []
        self.agentic = agentic

    def __call__(self, name, args):
        self.calls.append(name)
        if name == "get_accounts":
            return {"accounts": [{"account_number": "ACC1", "agentic_allowed": self.agentic}]}
        if name == "review_equity_order":
            return {"order_checks": []}
        if name == "place_equity_order":
            return {"id": f"o{self.calls.count(name)}", "state": "queued"}
        if name == "get_equity_positions":
            return {"positions": []}
        if name == "get_equity_orders":
            return {"orders": []}
        return {}


def live_engine(make_engine, ledger, mode="live", live_ok=True, agentic=True):
    tools = FakeTools(agentic)
    cfg = Config(mode=mode, **NO_APPROVAL)
    engine = make_engine(cfg, broker=RobinhoodBroker(tools, "ACC1", ledger))
    if live_ok:
        (engine.home / "LIVE_OK").write_text("ok", encoding="utf-8")
    return engine, tools


def test_live_needs_mode_live_ok_and_agentic_account(make_engine, ledger, real_orders):
    engine, tools = live_engine(make_engine, ledger)
    assert engine.status()["mode"] == "live"
    results = engine.rebalance(NOW)
    assert tools.calls.count("place_equity_order") == 3 and [r["status"] for r in results] == ["submitted"] * 3
    assert engine.rebalance(NOW)[0]["status"] == "open" and tools.calls.count("place_equity_order") == 3


@pytest.mark.parametrize("kwargs, word", [
    ({"mode": "practice"}, "practice"), ({"live_ok": False}, "LIVE_OK"), ({"agentic": False}, "agentic"),
])
def test_otherwise_it_stays_in_practice_and_says_why(make_engine, ledger, real_orders, kwargs, word):
    engine, tools = live_engine(make_engine, ledger, **kwargs)
    status = engine.status()
    assert status["mode"] == "practice" and word in status["mode_reason"]
    engine.rebalance(NOW)
    assert "place_equity_order" not in tools.calls and "review_equity_order" not in tools.calls
    assert set(ledger.positions()) == {"AAA", "BBB", "CCC"}  # traded with pretend fills instead


def test_paused_instead_of_practice_when_fallback_is_off(make_engine, ledger, real_orders):
    tools = FakeTools()
    engine = make_engine(Config(mode="live", **NO_APPROVAL), broker=RobinhoodBroker(tools, "ACC1", ledger), paper_fallback=False)
    assert engine.rebalance(NOW) == [] and ledger.positions() == {} and "place_equity_order" not in tools.calls


def test_snapshot_once_per_day(make_engine, real_orders, ledger):
    engine = make_engine(Config(**NO_APPROVAL), prices={"AAA": 100.0, "BBB": 50.0, "CCC": 20.0, "DDD": 10.0, "SPY": 400.0})
    assert engine.write_snapshot("2026-03-02T21:00:00+00:00") is True
    assert engine.write_snapshot("2026-03-02T23:00:00+00:00") is False
    engine.price_table["SPY"] = 440.0
    assert engine.write_snapshot("2026-03-03T21:00:00+00:00") is True
    assert [p[1] for p in ledger.series("benchmark")] == pytest.approx([300.0, 330.0])
    assert [p[1] for p in ledger.series("equity")] == pytest.approx([300.0, 300.0])


def test_invalid_config_is_refused_at_construction(make_engine):
    with pytest.raises(ValueError):
        make_engine(Config(pot_cap_usd=float("nan")))
