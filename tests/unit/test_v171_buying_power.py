"""1.7.1: the broker's buying power is read once a minute in live mode, every read is remembered with its time,
and what Meowth shows its partner is that figure (not a fixed fallback)."""
import time
from types import SimpleNamespace

import pytest

from meowth import partner_side, runner
from meowth.config import Config

DAY1 = "2026-11-02T15:00:00+00:00"


@pytest.fixture(autouse=True)
def rehearsal(monkeypatch):
    monkeypatch.setenv("TRIUMVIRATE_SANDBOX", "1")


def test_a_watch_reads_the_broker_and_remembers_when(live_world):
    world = live_world(deposit=600.0, pot_cap_usd=600.0)
    engine = world.engine
    assert engine.buying_power_seen is None and engine.buying_power_now() == (None, None)
    before = time.time()
    assert engine.watch_buying_power() == 600.0
    value, at = engine.buying_power_seen
    assert value == 600.0 and before <= at <= time.time()
    power, age = engine.buying_power_now()
    assert power == 600.0 and 0 <= age < 5
    world.fake.buying_power = 480.0                     # the owner took money out
    assert engine.watch_buying_power() == 480.0 and engine.buying_power_now()[0] == 480.0


def test_an_old_or_failed_read_is_never_shown_as_current(live_world):
    world = live_world(deposit=600.0, pot_cap_usd=600.0)
    engine = world.engine
    engine.watch_buying_power()
    engine.buying_power_seen = (600.0, time.time() - 400)
    power, age = engine.buying_power_now()
    assert power is None and age >= 400

    def boom():
        raise RuntimeError("down")

    world.broker.buying_power_usd = boom
    assert engine.watch_buying_power() is None and engine.buying_power_seen[0] == 600.0     # the old read keeps its old time
    for bad in (float("nan"), -5.0):
        world.broker.buying_power_usd = lambda bad=bad: bad
        assert engine.watch_buying_power() is None


def test_practice_mode_and_dry_runs_do_not_ask_the_broker(make_engine):
    engine = make_engine()
    asked = []
    engine.broker.buying_power_usd = lambda: asked.append(1) or 1.0
    assert engine.watch_buying_power() is None and asked == []


def test_every_other_read_of_buying_power_refreshes_it_too(live_world):
    world = live_world(deposit=600.0, pot_cap_usd=300.0, pot_source="buying_power", max_order_usd=250.0,
                       split_orders=True, top_n=1, winners=("SPY",))
    world.engine.supervised_live = False
    world.engine.rebalance(DAY1)                        # reads it for the pot and before the buy
    assert world.engine.buying_power_seen is not None and world.engine.buying_power_now()[0] is not None


class FakeEngine:
    def __init__(self, power, cash):
        self.power, self.watched, self.synced = power, 0, 0
        self.cash = cash

    def watch_buying_power(self):
        self.watched += 1
        return self.power

    def sync_live_cash(self):
        self.synced += 1

    def reconcile_open(self):
        pass


def loop_of(engine, mode="live"):
    ledger = SimpleNamespace(open_orders=lambda: [], cash_usd=lambda: engine.cash)
    loop = runner.Loop.__new__(runner.Loop)
    loop.runtime = SimpleNamespace(mode=mode, engine=engine, ledger=ledger)
    loop._last_reconcile = loop._last_sync = time.monotonic()      # the 5-minute sync is not due
    loop._last_power = loop._last_power_sync = 0.0
    loop._slow = False
    return loop


def test_the_loop_reads_it_once_a_minute_and_only_in_live_mode():
    engine = FakeEngine(600.0, 600.0)
    loop = loop_of(engine)
    loop.live_upkeep()
    loop.live_upkeep()
    assert engine.watched == 1 and engine.synced == 0               # read once; the books agree: nothing to do
    loop._last_power -= runner.POWER_WATCH_SECONDS + 1
    loop.live_upkeep()
    assert engine.watched == 2
    practice = FakeEngine(600.0, 600.0)
    loop_of(practice, mode="practice").live_upkeep()
    assert practice.watched == 0
    assert runner.POWER_WATCH_SECONDS == 60.0


def test_a_difference_from_the_books_is_put_right_at_once_but_not_every_minute():
    engine = FakeEngine(480.0, 600.0)
    loop = loop_of(engine)
    loop.live_upkeep()
    assert engine.synced == 1
    loop._last_power -= runner.POWER_WATCH_SECONDS + 1
    loop.live_upkeep()
    assert engine.watched == 2 and engine.synced == 1               # still different a minute later: not again yet
    loop._last_power -= runner.POWER_WATCH_SECONDS + 1
    loop._last_power_sync -= 2 * runner.POWER_WATCH_SECONDS + 1
    loop.live_upkeep()
    assert engine.synced == 2
    unreadable = FakeEngine(None, 600.0)
    loop_of(unreadable).live_upkeep()
    assert unreadable.synced == 0


def runtime_of(cfg, power=None, age=0.0, invested=0.0):
    engine = SimpleNamespace(partner_values={}, allocation_folder=None)
    engine.owner_cfg = lambda: cfg
    engine.is_dry_run = lambda: False
    engine.buying_power_now = lambda: (power if age <= 180 else None, None if power is None else age)
    status = {"mode": "live", "live_paused": False, "trading_paused": "", "cash_usd": 1119.84, "invested_usd": invested,
              "equity_usd": 1119.84 + invested, "lifetime_income_usd": 0.0, "positions": [], "open_orders": [],
              "pending_approvals": [], "next_rebalance": "Mon", "next_trading_window": "Mon", "index_core": "50% in SPY"}
    return SimpleNamespace(engine=engine, chat_status=lambda: status)


def test_the_desk_shows_the_real_pot_not_the_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEET_BUDGET_DIR", str(tmp_path))            # allocation settings: none = the whole account
    cfg = Config(mode="live", pot_cap_usd=300.0, pot_source="buying_power", max_order_usd=250.0, split_orders=True,
                 core_weight=0.5)
    runtime = runtime_of(cfg, power=1119.84, age=12.0)
    desk = partner_side.desk(runtime)
    assert desk["buying_power_usd"] == 1119.84 and desk["buying_power_read_seconds_ago"] == 12
    cent = pytest.approx(1119.84, abs=0.011)                         # the allocation rule rounds down to the cent
    assert desk["jacobs_limits"]["pot_usd_now"] == cent and "all the money" in desk["jacobs_limits"]["pot_is"]
    assert partner_side.knobs(runtime.engine, partner_side.current_pot(runtime)[0])["work_pot_usd"]["max"] == cent
    held = partner_side.desk(runtime_of(cfg, power=519.84, age=5.0, invested=600.0))
    assert held["jacobs_limits"]["pot_usd_now"] == cent              # buying power + what it holds
    stale = partner_side.desk(runtime_of(cfg, power=1119.84, age=900.0))
    assert stale["buying_power_usd"] is None and stale["buying_power_read_seconds_ago"] == 900
    assert stale["jacobs_limits"]["pot_usd_now"] == 300.0 and "not been read" in stale["jacobs_limits"]["pot_is"]
    fixed = partner_side.desk(runtime_of(Config(mode="live", pot_cap_usd=300.0), power=1119.84, age=5.0))
    assert fixed["jacobs_limits"]["pot_usd_now"] == 300.0 and "fixed by Jacob" in fixed["jacobs_limits"]["pot_is"]
    assert fixed["buying_power_usd"] == 1119.84
