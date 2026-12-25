"""Application wiring and the run loop: live homes, catch-up, bounded retries, honest prices."""

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

import meowth
from meowth import app as app_module
from meowth import runner, scheduler
from meowth.__main__ import broker_checks, main
from meowth.app import HistorySource, build_runtime, doctor_passed, ensure_home
from meowth.broker import MarketData, RobinhoodBroker
from meowth.config import Config, unreachable_settings
from meowth.data import PriceBook, PriceError
from meowth.ledger import Ledger

try:  # works with every pytest import mode
    from .conftest import LIVE_PRICES, SlowRobinhood
except ImportError:
    from conftest import LIVE_PRICES, SlowRobinhood

ROOT = Path(__file__).resolve().parents[2]


def utc(*parts):
    return datetime(*parts, tzinfo=timezone.utc)


def cli(*args, env_extra=None, timeout=60):
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT), os.environ.get("PYTHONPATH", "")]),
           "DRY_RUN": "1", "TRIUMVIRATE_SANDBOX": "1", "PYTHONIOENCODING": "utf-8"}
    env.pop("MEOWTH_HOME", None)
    env.update(env_extra or {})
    return subprocess.run([sys.executable, "-m", "meowth", *args], capture_output=True, text=True, timeout=timeout,
                          cwd=str(ROOT), env=env)


class Clock:
    """An injected wall clock plus a matching monotonic clock."""

    def __init__(self, now, monkeypatch):
        self.now = now
        self.mono = 1000.0
        monkeypatch.setattr(time, "monotonic", lambda: self.mono)

    def __call__(self):
        return self.now

    def advance(self, seconds, to=None):
        self.mono += seconds
        if to is not None:
            self.now = to


# ---------------------------------------------------------------- D8: no implicit home


def test_every_command_needs_a_home(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("MEOWTH_HOME", raising=False)
    beside = list(ROOT.parent.glob("config.toml"))  # the code folder may itself sit inside a real home folder
    for command in (["status"], ["rebalance", "--dry-run"], ["liquidate"], ["open"], ["doctor"], ["run"]):
        assert main(command) == 2
        assert "--home" in capsys.readouterr().out
    assert list(ROOT.parent.glob("config.toml")) == beside  # nothing was created beside the code folder
    result = cli("status", env_extra={"MEOWTH_HOME": str(tmp_path / "from-env")})
    assert result.returncode == 0 and (tmp_path / "from-env" / "config.toml").is_file()
    assert cli("status").returncode == 2


# ---------------------------------------------------------------- D4: a live home never trades the practice book


def practice_home_with_positions(tmp_path, monkeypatch):
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    home = tmp_path / "home"
    ensure_home(home)
    (home / "config.toml").write_text("approval_threshold_usd = 1000000.0\n", encoding="utf-8")
    runtime = build_runtime(home)
    answer = runner.carry_out(runtime, "rebalance")
    assert answer["ok"] and len(runtime.ledger.positions()) == 3
    runtime.close()
    return home


def test_live_home_refuses_trading_commands_and_leaves_the_practice_book_alone(tmp_path, monkeypatch):
    home = practice_home_with_positions(tmp_path, monkeypatch)
    (home / "config.toml").write_text('mode = "live"\napproval_threshold_usd = 1000000.0\n', encoding="utf-8")
    (home / "LIVE_OK").write_text("ok", encoding="utf-8")
    runtime = build_runtime(home, connect=True)
    assert runtime.mode == "practice" and runtime.paused and "doctor" in runtime.mode_reason
    for command in ("liquidate", "rebalance"):
        answer = runner.carry_out(runtime, command)
        assert answer["ok"] is False and answer["results"] == [] and "not active" in answer["message"]
    assert runtime.engine.liquidate()[0]["status"] == "error" and runtime.engine.rebalance() == []
    assert len(runtime.ledger.positions()) == 3  # the practice positions were not touched
    status = runtime.engine.status()
    assert status["mode"] == "practice" and "not active" in status["trading_paused"]
    runtime.close()
    assert not (home / "data" / "ledger_live.db").exists()
    for args in (("liquidate", "--yes"), ("liquidate", "--symbol", "SPY", "--yes"), ("rebalance",)):
        result = cli(*args, "--home", str(home))
        assert result.returncode == 1 and "Nothing was traded" in result.stdout, result.stdout
    book = Ledger(home / "data" / "ledger.db")
    assert len(book.positions()) == 3
    book.close()
    shown = cli("status", "--home", str(home))
    assert shown.returncode == 0 and "NOT TRADING" in shown.stdout


def live_runtime(tmp_path, monkeypatch, fake, doctor_ok=True, proven=True):
    """A runtime built by the application over SlowRobinhood, with the connection step replaced."""
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    monkeypatch.setenv("MEOWTH_ROBINHOOD_ACCOUNT", "ACC1")
    home = tmp_path / "home"
    paths = ensure_home(home)
    (home / "config.toml").write_text(
        'mode = "live"\napproval_threshold_usd = 1000000.0\nallowlist = ["GLD", "IWM", "QQQ", "SPY", "TLT"]\n', encoding="utf-8"
    )
    (home / "LIVE_OK").write_text("ok", encoding="utf-8")
    if proven:  # 1.4.0: these tests are about an account whose first real order was already checked
        (paths.data / "live_proof.json").write_text('{"version": "test"}', encoding="utf-8")
    if doctor_ok:
        paths.doctor_marker.write_text(json.dumps({"version": meowth.__version__, "passed": True}), encoding="utf-8")

    class Connection:
        def __init__(self):
            self.call_tool, self.gen, self.up, self.closed = fake, 1, True, False

        def generation(self):
            return self.gen

        def connected(self):
            return self.up

        def close(self):
            self.closed = True

    connection = Connection()
    monkeypatch.setattr(app_module, "open_connection", lambda _paths, _env: (connection, ""))
    return build_runtime(home, connect=True), connection


def month_history(now, rising_symbols=("GLD", "QQQ", "SPY")):
    """16 completed monthly bars per fund ending the month before `now`."""
    labels = []
    year, month = now.year, now.month
    for _ in range(16):
        month -= 1
        if month == 0:
            year, month = year - 1, 12
        labels.append(f"{year:04d}-{month:02d}")
    labels.reverse()
    history = {}
    for symbol, last in LIVE_PRICES.items():
        step = 1.03 if symbol in rising_symbols else 0.98
        history[symbol] = [(label, last / step ** (len(labels) - 1 - i)) for i, label in enumerate(labels)]
    return history


def test_live_needs_a_passed_doctor_run_for_this_version(tmp_path, monkeypatch):
    fake = SlowRobinhood(LIVE_PRICES)
    runtime, connection = live_runtime(tmp_path, monkeypatch, fake, doctor_ok=False)
    assert runtime.mode == "practice" and runtime.paused and "doctor" in runtime.mode_reason and fake.calls == []
    runtime.close()
    paths = ensure_home(tmp_path / "home")
    paths.doctor_marker.write_text(json.dumps({"version": "0.0.1", "passed": True}), encoding="utf-8")
    assert doctor_passed(paths) is False  # a pass for another version does not count
    paths.doctor_marker.write_text(json.dumps({"version": meowth.__version__, "passed": True}), encoding="utf-8")
    runtime, connection = live_runtime(tmp_path, monkeypatch, fake)
    assert runtime.mode == "live" and runtime.books == "live" and not runtime.paused
    assert (tmp_path / "home" / "data" / "ledger_live.db").is_file() and runtime.engine.status()["mode"] == "live"
    runtime.close()
    assert connection.closed
    # once a live ledger exists, a failed start shows the LIVE books, paused, never the practice book
    fake.agentic = False
    runtime, _ = live_runtime(tmp_path, monkeypatch, fake)
    status = runtime.engine.status()
    assert runtime.books == "live" and status["mode"] == "live" and status["live_paused"] is True
    assert runner.carry_out(runtime, "liquidate")["ok"] is False
    runtime.close()


def test_doctor_checks_pass_on_good_shapes_and_fail_closed_on_bad_ones():
    now = utc(2026, 11, 10, 16, 0)
    fake = SlowRobinhood(LIVE_PRICES, buying_power=4321.09)
    fake.history = month_history(now)
    symbols = tuple(LIVE_PRICES)
    broker = RobinhoodBroker(fake, "ACC1", Ledger(":memory:"))
    results = broker_checks(broker, symbols, now)
    assert [tool for tool, _ok, _text in results] == [
        "get_accounts", "get_portfolio", "get_equity_positions", "get_equity_orders", "get_equity_quotes",
        "get_equity_historicals", "get_trade_approval_setting"]
    assert all(ok for _tool, ok, _text in results), results
    text = " ".join(detail for _tool, _ok, detail in results)
    assert "ACC1" not in text and "4321" not in text  # never the account number or a balance
    assert not {"place_equity_order", "review_equity_order", "cancel_equity_order"} & set(fake.names())
    fake.history["TLT"] = fake.history["TLT"][:-1]          # one fund is missing last month
    fake._get_portfolio = lambda args: {"cash": "1.00"}      # buying power is not where it is expected
    del fake.prices["IWM"]                                   # no quote for one fund
    outcome = {tool: ok for tool, ok, _text in broker_checks(broker, symbols, now)}
    assert outcome["get_portfolio"] is False and outcome["get_equity_quotes"] is False
    assert outcome["get_equity_historicals"] is False and outcome["get_accounts"] is True


def test_doctor_broker_fails_without_a_connection_and_writes_no_marker(tmp_path):
    home = tmp_path / "home"
    result = cli("doctor", "--home", str(home), "--broker")
    assert result.returncode == 1 and "[FAIL]" in result.stdout
    assert not (home / "data" / "doctor_ok.json").exists()


# ---------------------------------------------------------------- D6: the monthly run converges and catches up


def test_month_catches_up_after_a_missed_first_day_and_finishes_once(tmp_path, monkeypatch):
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    runtime = build_runtime(tmp_path / "home")
    try:
        clock = Clock(utc(2026, 11, 3, 14, 0), monkeypatch)  # Tuesday 09:00 New York; Monday was missed
        loop = runner.Loop(runtime, clock=clock)
        loop.tick()
        assert runtime.approvals.pending(clock.now.isoformat()) == [] and len(runtime.ledger.series("equity")) == 1
        clock.advance(3600, utc(2026, 11, 3, 15, 0))  # 10:00: inside the window on the SECOND trading day
        loop.tick()
        pending = runtime.approvals.pending(clock.now.isoformat())
        assert len(pending) == 3 and loop.done_month() is None
        assert "not finished" in runtime.notices[0] and "approval" in runtime.notices[0]
        for _ in range(5):  # ticks every few seconds: no new attempt, no new lines
            clock.advance(5)
            loop.tick()
        assert len(runtime.approvals.pending(clock.now.isoformat())) == 3
        assert len([row for row in runtime.ledger.activity(kind="rebalance") if row["data"]["status"] == "working"]) == 1
        for item in pending:
            runtime.approvals.approve(item["id"], by="owner", now=clock.now.isoformat())
        clock.advance(5)
        loop.tick()  # a fresh approval is acted on at once
        assert len(runtime.ledger.positions()) == 3 and loop.done_month() == "2026-11" and runtime.notices == []
        clock.advance(86400, utc(2026, 11, 4, 15, 0))
        loop.tick()
        assert runtime.ledger.orders_today("2026-11-04") == 0  # the month is done: once per month
        assert len(runtime.ledger.series("equity")) == 2
    finally:
        runtime.close()


def test_stop_keeps_the_month_open_and_resume_finishes_it(tmp_path, monkeypatch):
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    home = tmp_path / "home"
    ensure_home(home)
    (home / "config.toml").write_text("approval_threshold_usd = 1000000.0\n", encoding="utf-8")
    (home / "STOP").write_text("stop", encoding="utf-8")
    runtime = build_runtime(home)
    try:
        clock = Clock(utc(2026, 11, 2, 15, 0), monkeypatch)
        loop = runner.Loop(runtime, clock=clock)
        loop.tick()
        assert loop.done_month() is None and "Stop is on" in runtime.notices[0]
        assert len(runtime.ledger.activity(kind="refused")) == 3
        clock.advance(400)
        loop.tick()
        assert len(runtime.ledger.activity(kind="refused")) == 3  # one line per order, not one per attempt
        (home / "STOP").unlink()
        clock.advance(400, utc(2026, 11, 5, 15, 0))
        loop.tick()
        assert len(runtime.ledger.positions()) == 3 and loop.done_month() == "2026-11"
    finally:
        runtime.close()


def test_unfinished_month_is_reported_once(tmp_path, monkeypatch):
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    runtime = build_runtime(tmp_path / "home")
    try:
        told = []
        clock = Clock(utc(2026, 11, 2, 15, 0), monkeypatch)
        loop = runner.Loop(runtime, clock=clock, notify=told.append)
        loop.tick()  # approvals requested, never answered
        clock.advance(30 * 86400, utc(2026, 12, 1, 12, 0))
        loop.tick()
        loop.tick()
        late = [row for row in runtime.ledger.activity(kind="rebalance") if row["data"]["status"] == "unfinished"]
        assert len(late) == 1 and "2026-11" in late[0]["message"] and "did not finish" in late[0]["message"]
        assert any("did not finish" in text for text in told) and any("2026-11" in note for note in runtime.notices)
    finally:
        runtime.close()


def test_live_loop_reconciles_after_a_reconnect_and_finishes_when_orders_fill(tmp_path, monkeypatch):
    now = utc(2026, 11, 2, 15, 0)
    fake = SlowRobinhood(LIVE_PRICES)
    fake.history = month_history(now)
    runtime, connection = live_runtime(tmp_path, monkeypatch, fake)
    try:
        clock = Clock(now, monkeypatch)
        monkeypatch.setattr(runtime.engine, "market_open", lambda: scheduler.market_is_open(clock.now))
        runtime.history.clock = clock
        loop = runner.Loop(runtime, clock=clock)
        loop.tick()   # the owner's 300 USD is in the account: recorded as a deposit, then the buys go out
        assert runtime.ledger.net_deposits_usd() == 300.0 and fake.dollars_placed() == 300.0
        assert loop.done_month() is None and "not filled yet" in runtime.notices[0]
        assert "Robinhood monthly closes" in runtime.engine.status()["prices_info"]["note"]
        clock.advance(120)
        loop.tick()
        assert fake.dollars_placed() == 300.0  # still open: nothing is sent twice
        connection.gen += 1  # the connection dropped and came back
        fake.fill()
        calls_before = len(fake.calls)
        clock.advance(5)
        loop.tick()
        first = [name for name, _ in fake.calls[calls_before:]]
        assert first[0] == "get_equity_orders" and "get_accounts" in first  # reconcile first, account re-checked
        assert len(runtime.ledger.positions()) == 3 and runtime.ledger.open_orders() == []
        clock.advance(400)
        loop.tick()
        assert loop.done_month() == "2026-11" and not runtime.engine.needs_attention()
        # outside market hours the command-line request is refused for a live home
        clock.advance(10, utc(2026, 11, 3, 2, 0))
        assert runner.carry_out(runtime, "rebalance", now=clock.now)["ok"] is False
        sold = runner.carry_out(runtime, "liquidate", now=clock.now)
        assert sold["ok"] is False and "market is closed" in sold["message"] and len(runtime.ledger.positions()) == 3
    finally:
        runtime.close()


def test_command_line_requests_are_carried_out_by_the_running_process(tmp_path, monkeypatch):
    home = practice_home_with_positions(tmp_path, monkeypatch)
    runtime = build_runtime(home)
    try:
        paths = runtime.paths
        loop = runner.Loop(runtime, clock=lambda: utc(2026, 11, 7, 3, 0))
        answers = []
        asker = threading.Thread(target=lambda: answers.append(runner.hand_over(paths, "liquidate", "SPY", wait_seconds=10)))
        asker.start()
        deadline = time.monotonic() + 5
        while not list(paths.requests.glob("*.json")) and time.monotonic() < deadline:
            time.sleep(0.01)
        loop.requests(loop.clock())
        asker.join(timeout=10)
        assert answers[0]["ok"] is True and [item["symbol"] for item in answers[0]["results"]] == ["SPY"]
        assert "SPY" not in runtime.ledger.positions() and list(paths.requests.iterdir()) == []
        assert runner.hand_over(paths, "liquidate", None, wait_seconds=0.3) is None  # nobody answers: withdrawn
        assert list(paths.requests.iterdir()) == []
        loop.requests(loop.clock())
        assert len(runtime.ledger.positions()) == 2  # the withdrawn request is never carried out later
    finally:
        runtime.close()


def test_trading_command_hands_over_when_the_home_is_locked(tmp_path, monkeypatch):
    home = practice_home_with_positions(tmp_path, monkeypatch)
    lock = runner.HomeLock(ensure_home(home).lock)
    assert lock.acquire()
    try:
        monkeypatch.setattr(runner, "REQUEST_WAIT_SECONDS", 0.3)
        monkeypatch.setattr(runner.hand_over, "__defaults__", (0.3,))
        assert main(["liquidate", "--home", str(home), "--yes"]) == 1  # nobody answered: nothing happened
    finally:
        lock.release()
    book = Ledger(home / "data" / "ledger.db")
    assert len(book.positions()) == 3
    book.close()
    assert main(["liquidate", "--home", str(home), "--symbol", "SPY", "--yes"]) == 0


# ---------------------------------------------------------------- D7 / F13: price history


class CountingReader:
    def __init__(self, history=None, fail=False):
        self.history, self.fail, self.calls = history or {}, fail, 0

    def monthly_closes(self, symbols, start_time):
        self.calls += 1
        if self.fail:
            raise RuntimeError("history unavailable")
        return {symbol: self.history.get(symbol, []) for symbol in symbols}

    def quotes(self, symbols):
        return {}


def test_history_requests_are_bounded(monkeypatch):
    clock = Clock(utc(2026, 12, 1, 15, 0), monkeypatch)
    reader = CountingReader(fail=True)
    source = HistorySource(PriceBook(), reader, tuple(LIVE_PRICES), live=True, clock=clock)
    for _ in range(120):  # ten minutes of five-second ticks
        with pytest.raises(PriceError):
            source.closes()
        clock.advance(5)
    assert reader.calls == 1  # one request, however often the loop asks within ten minutes
    for _ in range(200):  # the rest of the day, asked every 10 minutes
        clock.advance(601)
        with pytest.raises(PriceError):
            source.closes()
    assert reader.calls == 12 and "Warning" in source.info()["note"]


def test_live_signal_uses_one_consistent_broker_history(monkeypatch):
    now = utc(2026, 12, 1, 15, 0)
    clock = Clock(now, monkeypatch)
    history = month_history(now)
    reader = CountingReader(history)
    source = HistorySource(PriceBook(), reader, tuple(LIVE_PRICES), live=True, clock=clock)
    closes = source.closes()
    assert set(closes) == set(LIVE_PRICES) and all(len(series) == 13 for series in closes.values())
    assert closes["SPY"][-1] == LIVE_PRICES["SPY"]
    source.closes()
    assert reader.calls == 1  # cached for the month
    info = source.info()
    assert info["source"] == "broker" and "not for dividends" in info["note"]


def test_practice_says_plainly_that_prices_are_the_frozen_sample(monkeypatch):
    clock = Clock(utc(2026, 11, 10, 15, 0), monkeypatch)
    source = HistorySource(PriceBook(), None, ("SPY", "QQQ"), live=False, clock=clock)
    assert len(source.closes()["SPY"]) >= 13
    info = source.info()
    assert info["source"] == "bundled" and info["stale"] is False
    assert "bundled sample" in info["note"] and "Not live" in info["note"] and "October 2026" in info["note"]
    clock.now = utc(2027, 3, 10, 15, 0)
    later = source.info()
    assert later["stale"] is True and "older than last month" in later["note"]
    assert source.closes()  # practice still runs on the sample
    with pytest.raises(PriceError):
        HistorySource(PriceBook(), None, ("SPY",), live=True, clock=clock).closes()  # live never trades on it


def test_practice_can_read_real_prices_without_an_account():
    fake = SlowRobinhood(LIVE_PRICES)
    fake.history = month_history(utc(2026, 11, 10))
    market = MarketData(fake)
    assert market.quotes(["SPY", "TLT", "NOPE"]) == {"SPY": 400.0, "TLT": 80.0}
    assert len(market.monthly_closes(["SPY"], "2025-07-01T00:00:00Z")["SPY"]) == 16
    assert set(fake.names()) == {"get_equity_quotes", "get_equity_historicals"}


# ---------------------------------------------------------------- D10: settings that cannot be carried out


def test_unreachable_settings_are_named_in_plain_words():
    assert unreachable_settings(Config()) == []
    for cfg, setting in ((Config(core_weight=0.5), "max_order_usd"), (Config(core_weight=1.0), "core_weight"),
                         (Config(top_n=1), "top_n"), (Config(pot_cap_usd=0), "pot_cap_usd"),
                         (Config(max_order_usd=0), "max_order_usd"), (Config(max_orders_per_day=0), "max_orders_per_day")):
        notes = unreachable_settings(cfg)
        assert notes and setting in " ".join(notes), cfg
    assert unreachable_settings(Config(core_weight=0.5, max_order_usd=200.0)) == []


def test_refusal_and_status_say_which_setting_to_change(make_engine, ledger, real_orders):
    try:
        from .conftest import SYMBOLS
    except ImportError:
        from conftest import SYMBOLS

    engine = make_engine(Config(allowlist=SYMBOLS, core_symbol="AAA", core_weight=1.0, approval_threshold_usd=1e9))
    results = engine.rebalance("2026-11-02T15:00:00+00:00")
    assert results[0]["status"] == "refused" and "Raise max_order_usd to at least 300.00" in results[0]["reason"]
    assert "core_weight" in ledger.activity(kind="refused")[0]["message"]
    assert engine.status()["config_warnings"] == unreachable_settings(engine.cfg) != []


def test_proposal_names_the_cap_instead_of_a_step_the_caps_would_refuse(tmp_path, ledger):
    from meowth import proposals

    for day in range(1, 131):
        month, dom = divmod(day - 1, 28)
        ledger.record_snapshot(f"2026-{month + 1:02d}-{dom + 1:02d}", 270.0, 0.0, 300.0)
    tight = Config(core_weight=0.25)  # the next step (0.50) would need a 200 USD order; the cap is 150
    path = proposals.review_against_benchmark(tmp_path / "p", ledger, tight, month="2026-06")
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["suggested_config_changes"] == {"max_order_usd": 200.0} and "max_order_usd" in payload["summary"]
    roomy = Config(core_weight=0.25, max_order_usd=300.0)
    path = proposals.review_against_benchmark(tmp_path / "q", ledger, roomy, month="2026-06")
    assert json.loads(path.read_text(encoding="utf-8"))["suggested_config_changes"] == {"core_symbol": "SPY", "core_weight": 0.5}


# ---------------------------------------------------------------- D9 / D11: start-up errors, snapshot retry, logging


def test_a_bad_config_line_is_explained_and_logged(tmp_path):
    home = tmp_path / "home"
    ensure_home(home)
    with (home / "config.toml").open("a", encoding="utf-8") as handle:
        handle.write("pot_cap_usd = 300,0\n")
    result = cli("run", "--home", str(home))
    assert result.returncode == 1
    assert "config.toml" in result.stdout and "line" in result.stdout and "could not start" in result.stdout
    assert "config.toml" in (home / "logs" / "meowth.log").read_text(encoding="utf-8")
    assert cli("status", "--home", str(home)).returncode == 1


def test_a_damaged_ledger_is_explained(tmp_path):
    home = tmp_path / "home"
    ensure_home(home)
    (home / "data" / "ledger.db").write_bytes(b"this is not a database at all, " * 40)
    result = cli("run", "--home", str(home))
    assert result.returncode == 1 and "backups" in result.stdout and "data" in result.stdout


def test_snapshot_is_retried_later_the_same_day(tmp_path, monkeypatch):
    monkeypatch.delenv("DRY_RUN", raising=False)
    runtime = build_runtime(tmp_path / "home")
    try:
        clock = Clock(utc(2026, 11, 7, 3, 0), monkeypatch)  # a Saturday: only the daily work runs
        loop = runner.Loop(runtime, clock=clock)
        real_quote = runtime.engine.quote
        runtime.engine.quote = lambda symbol: (_ for _ in ()).throw(RuntimeError("no price"))
        loop.tick()
        assert runtime.ledger.series("equity") == []
        assert list((tmp_path / "home" / "backups").glob("ledger-2026-11-07.db"))  # the backup does not wait
        runtime.engine.quote = real_quote
        clock.advance(60)
        loop.tick()
        assert runtime.ledger.series("equity") == []  # not before the retry gap
        clock.advance(600)
        loop.tick()
        assert len(runtime.ledger.series("equity")) == 1
    finally:
        runtime.close()


def test_debug_level_does_not_switch_on_third_party_debug_logging(tmp_path):
    import logging

    paths = ensure_home(tmp_path / "home")
    app_module.setup_logging(paths, "DEBUG", console=False, filename="cli.log")
    try:
        assert logging.getLogger("meowth").level == logging.DEBUG
        assert logging.getLogger().level >= logging.INFO
        for name in ("mcp", "httpx", "discord", "httpcore"):
            assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING
        logging.getLogger("meowth.test").debug("own debug line")
        logging.getLogger("mcp.client").debug("third-party debug line with details")
        text = (paths.logs / "cli.log").read_text(encoding="utf-8")
        assert "own debug line" in text and "third-party" not in text
    finally:
        app_module.setup_logging(paths, "INFO", console=False, filename="cli.log")
        for handler in list(logging.getLogger().handlers):
            if getattr(handler, "_meowth", False):
                logging.getLogger().removeHandler(handler)
                handler.close()


def test_scheduler_catch_up_and_early_close():
    assert scheduler.monthly_run_due(utc(2026, 11, 3, 15, 0), None) is True       # second trading day
    assert scheduler.monthly_run_due(utc(2026, 11, 3, 15, 0), "2026-10") is True
    assert scheduler.monthly_run_due(utc(2026, 11, 3, 15, 0), "2026-11") is False  # done this month
    assert scheduler.monthly_run_due(utc(2026, 11, 7, 15, 0), None) is False       # Saturday
    assert scheduler.monthly_run_due(utc(2026, 11, 3, 21, 0), None) is False       # after the window
    # 3 July 2028 is a first trading day that closes at 13:00 New York: the window ends at 12:30
    assert scheduler.is_early_close(scheduler.first_trading_day(2028, 7))
    assert scheduler.monthly_run_due(utc(2028, 7, 3, 16, 30), None) is True        # 12:30
    assert scheduler.monthly_run_due(utc(2028, 7, 3, 16, 31), None) is False
    assert scheduler.market_is_open(utc(2028, 7, 3, 16, 59)) and not scheduler.market_is_open(utc(2028, 7, 3, 17, 0))


def test_a_request_windows_will_not_let_us_read_yet_is_not_thrown_away(tmp_path, monkeypatch):
    """2.7.0: an owner's command was deleted unread when the first read of its new file was refused."""
    home = practice_home_with_positions(tmp_path, monkeypatch)
    runtime = build_runtime(home)
    try:
        loop = runner.Loop(runtime, clock=lambda: utc(2026, 11, 7, 3, 0))
        folder = runtime.paths.requests
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{'a' * 32}.json"
        path.write_text(json.dumps({"command": "liquidate", "symbol": "SPY", "asked": datetime.now(timezone.utc).isoformat(), "wait": 60,
                                    "details": {}}), encoding="utf-8")
        real, refusals = Path.read_bytes, [99]

        def read_bytes(self):
            if self == path and refusals[0]:
                refusals[0] -= 1
                raise PermissionError(13, "in use")
            return real(self)

        monkeypatch.setattr(Path, "read_bytes", read_bytes)
        loop.requests(loop.clock())
        assert path.exists() and "SPY" in runtime.ledger.positions()  # refused for longer than it waits: still there
        refusals[0] = 1
        loop.requests(loop.clock())  # refused once: read on the second try, in the same round
        answer = json.loads((folder / f"{'a' * 32}.result.json").read_text(encoding="utf-8"))
        assert answer["ok"] is True and not path.exists() and "SPY" not in runtime.ledger.positions()
    finally:
        runtime.close()


def test_an_answer_counts_even_when_its_file_cannot_be_deleted(tmp_path, monkeypatch):
    """2.2.0: the order was carried out, so the asker must hear it, whatever Windows says about the file."""
    home = practice_home_with_positions(tmp_path, monkeypatch)
    runtime = build_runtime(home)
    try:
        paths = runtime.paths
        loop = runner.Loop(runtime, clock=lambda: utc(2026, 11, 7, 3, 0))
        real, refused = Path.unlink, []

        def unlink(self, missing_ok=False):
            if self.name.endswith(".result.json"):
                refused.append(self.name)
                raise PermissionError(13, "in use")
            real(self, missing_ok=missing_ok)

        monkeypatch.setattr(Path, "unlink", unlink)
        answers = []
        asker = threading.Thread(target=lambda: answers.append(runner.hand_over(paths, "liquidate", "SPY", wait_seconds=10)))
        asker.start()
        while asker.is_alive():
            loop.requests(loop.clock())
            time.sleep(0.02)
        assert answers and answers[0]["ok"] is True and refused
        monkeypatch.setattr(Path, "unlink", real)
        left = [p for p in paths.requests.iterdir()]
        assert [p.name for p in left] == refused[:1]
        loop.requests(loop.clock())
        assert left[0].exists()  # kept for a while: its asker may still be on the way
        os.utime(left[0], (time.time() - 7200,) * 2)
        loop.requests(loop.clock())
        assert not left[0].exists()
    finally:
        runtime.close()
