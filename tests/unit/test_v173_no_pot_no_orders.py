"""1.7.3 (owner's choice 2026-11-24): in live mode with pot_source "buying_power", when Robinhood's buying power
cannot be read, the rebalance places NO order at all (nothing bought, nothing sold) instead of falling back to the
built-in pot_cap_usd figure. The month stays unfinished and is tried again later."""
import pytest

DAY1 = "2026-11-02T15:00:00+00:00"


@pytest.fixture(autouse=True)
def rehearsal(monkeypatch):
    monkeypatch.setenv("TRIUMVIRATE_SANDBOX", "1")


def _world(live_world):
    world = live_world(deposit=600.0, pot_cap_usd=300.0, pot_source="buying_power", max_order_usd=250.0,
                       split_orders=True, top_n=1, winners=("SPY",))
    world.engine.supervised_live = False
    return world


@pytest.mark.parametrize("bad", ["boom", float("nan"), -5.0])
def test_unreadable_buying_power_places_no_order(live_world, bad):
    world = _world(live_world)

    def broken():
        if bad == "boom":
            raise RuntimeError("down")
        return bad

    world.broker.buying_power_usd = broken
    results = world.engine.rebalance(DAY1)
    assert results == []
    assert "buying power could not be read" in world.engine.last_skip
    assert world.engine.ledger.open_orders() == []


def test_readable_buying_power_still_trades(live_world):
    world = _world(live_world)
    results = world.engine.rebalance(DAY1)
    assert world.engine.last_skip is None
    assert results, "with a readable buying power the rebalance plans orders as before"


def test_practice_mode_still_uses_the_fixed_pot(make_engine):
    engine = make_engine()
    assert engine.apply_money_limit(None, live=False) is None
