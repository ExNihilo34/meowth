"""Acceptance tests for meowth.ledger.Ledger (R4, R5, R6, R7, R-SAFE-4)."""
import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meowth.ledger import Ledger  # noqa: E402

T_OCT = "2026-10-15T15:00:00+00:00"
T1 = "2026-11-02T15:00:00+00:00"
T2 = "2026-11-03T15:00:00+00:00"
T3 = "2026-11-04T15:00:00+00:00"
T4 = "2026-11-05T15:00:00+00:00"
T5 = "2026-11-06T15:00:00+00:00"
T6 = "2026-11-09T15:00:00+00:00"
T7 = "2026-11-10T15:00:00+00:00"
T_DEC = "2026-12-02T15:00:00+00:00"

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


def cents(value):
    """Round a dollar amount to whole cents."""
    return int(round(float(value) * 100))


def quantity(ledger, symbol):
    """Held quantity of a symbol; 0.0 when the position is absent or closed."""
    position = ledger.positions().get(symbol)
    return float(position["quantity"]) if position else 0.0


def count(value):
    """`fills` in a summary is read as a count (a list of fills is also accepted)."""
    return value if isinstance(value, int) else len(value)


def has_dry_run_flag(obj):
    """True when a dict anywhere inside obj has a truthy 'dry_run' entry."""
    if isinstance(obj, dict):
        if obj.get("dry_run") in (True, 1):
            return True
        return any(has_dry_run_flag(v) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return any(has_dry_run_flag(v) for v in obj)
    return False


def reopen(ledger, path):
    """Close the ledger (when it offers close()) and open the same file again."""
    close = getattr(ledger, "close", None)
    if callable(close):
        close()
    del ledger
    return Ledger(path)


@pytest.fixture
def ledger(tmp_path):
    return Ledger(tmp_path / "ledger.db")


def test_r4_deposit_is_idempotent_by_external_id(ledger):
    """R4: a second identical deposit returns False and changes no total."""
    assert ledger.record_deposit(250.0, "dep-1", ts=T1) is True
    assert ledger.record_deposit(250.0, "dep-1", ts=T1) is False
    assert cents(ledger.cash_usd()) == 25000
    assert cents(ledger.net_deposits_usd()) == 25000


def test_r4_fill_dividend_and_withdrawal_are_idempotent(ledger):
    """R4: every record_* method stores an external_id once."""
    assert ledger.record_deposit(1000.0, "dep-1", ts=T1) is True
    assert ledger.record_fill("SPY", "buy", 2.0, 100.0, 0.0, "fill-1", ts=T2) is True
    assert ledger.record_fill("SPY", "buy", 2.0, 100.0, 0.0, "fill-1", ts=T2) is False
    assert ledger.record_dividend("SPY", 1.5, "div-1", ts=T3) is True
    assert ledger.record_dividend("SPY", 1.5, "div-1", ts=T3) is False
    assert ledger.record_withdrawal(100.0, "wd-1", ts=T4) is True
    assert ledger.record_withdrawal(100.0, "wd-1", ts=T4) is False
    assert cents(ledger.cash_usd()) == 100000 - 20000 + 150 - 10000
    assert quantity(ledger, "SPY") == pytest.approx(2.0)
    assert cents(ledger.dividends_usd()) == 150
    assert cents(ledger.net_deposits_usd()) == 90000


def test_r4_same_external_id_with_different_amount_raises(ledger):
    """R4: the same external_id with a different amount raises ValueError and changes nothing."""
    ledger.record_deposit(1000.0, "dep-1", ts=T1)
    ledger.record_fill("SPY", "buy", 2.0, 100.0, 0.0, "fill-1", ts=T2)
    ledger.record_dividend("SPY", 1.5, "div-1", ts=T3)
    ledger.record_withdrawal(100.0, "wd-1", ts=T4)
    with pytest.raises(ValueError):
        ledger.record_deposit(999.0, "dep-1", ts=T1)
    with pytest.raises(ValueError):
        ledger.record_fill("SPY", "buy", 2.0, 101.0, 0.0, "fill-1", ts=T2)
    with pytest.raises(ValueError):
        ledger.record_dividend("SPY", 2.5, "div-1", ts=T3)
    with pytest.raises(ValueError):
        ledger.record_withdrawal(50.0, "wd-1", ts=T4)
    assert cents(ledger.cash_usd()) == 100000 - 20000 + 150 - 10000
    assert quantity(ledger, "SPY") == pytest.approx(2.0)


def test_r4_data_survives_closing_and_reopening(tmp_path):
    """R4: totals are still there after the database file is closed and opened again."""
    path = tmp_path / "ledger.db"
    first = Ledger(path)
    first.record_deposit(500.0, "dep-1", ts=T1)
    first.record_fill("QQQ", "buy", 1.5, 100.0, 0.0, "fill-1", ts=T2)
    first.record_dividend("QQQ", 0.75, "div-1", ts=T3)
    second = reopen(first, path)
    assert cents(second.cash_usd()) == 50000 - 15000 + 75
    assert quantity(second, "QQQ") == pytest.approx(1.5)
    assert cents(second.dividends_usd()) == 75
    assert second.record_deposit(500.0, "dep-1", ts=T1) is False
    assert cents(second.cash_usd()) == 50000 - 15000 + 75


def test_r5_buy_sell_dividend_sequence_is_exact_to_the_cent(ledger):
    """R5: cash, positions, average cost, realized P&L, dividends, lifetime income, net deposits and equity."""
    ledger.record_deposit(1000.0, "dep-1", ts=T1)
    ledger.record_fill("SPY", "buy", 10.0, 50.0, 0.0, "buy-1", ts=T2)
    assert cents(ledger.cash_usd()) == 50000
    position = ledger.positions()["SPY"]
    assert float(position["quantity"]) == pytest.approx(10.0)
    assert cents(position["cost_basis_usd"]) == 50000
    assert cents(position["avg_cost"]) == 5000

    ledger.record_fill("SPY", "buy", 5.0, 60.0, 0.0, "buy-2", ts=T3)
    assert cents(ledger.cash_usd()) == 20000
    position = ledger.positions()["SPY"]
    assert float(position["quantity"]) == pytest.approx(15.0)
    assert cents(position["cost_basis_usd"]) == 80000
    assert float(position["avg_cost"]) == pytest.approx(800.0 / 15.0, abs=0.005)
    assert cents(ledger.realized_pnl_usd()) == 0

    # Sell 6 at 70 with a 1.00 fee: proceeds 420, cost 6 * 53.3333 = 320, realized 99.00.
    ledger.record_fill("SPY", "sell", 6.0, 70.0, 1.0, "sell-1", ts=T4)
    assert cents(ledger.cash_usd()) == 61900
    position = ledger.positions()["SPY"]
    assert float(position["quantity"]) == pytest.approx(9.0)
    assert cents(position["cost_basis_usd"]) == 48000
    assert float(position["avg_cost"]) == pytest.approx(800.0 / 15.0, abs=0.005)
    assert cents(ledger.realized_pnl_usd()) == 9900

    ledger.record_dividend("SPY", 4.5, "div-1", ts=T5)
    assert cents(ledger.cash_usd()) == 62350
    assert cents(ledger.dividends_usd()) == 450
    assert cents(ledger.lifetime_income_usd()) == 10350

    ledger.record_withdrawal(100.0, "wd-1", ts=T6)
    assert cents(ledger.cash_usd()) == 52350
    assert cents(ledger.net_deposits_usd()) == 90000
    assert cents(ledger.lifetime_income_usd()) == 10350
    assert cents(ledger.equity_usd({"SPY": 55.0})) == 52350 + 9 * 5500

    # Sell the remaining 9 at 40 with a 0.50 fee: proceeds 360, cost 480, realized -120.50.
    ledger.record_fill("SPY", "sell", 9.0, 40.0, 0.5, "sell-2", ts=T7)
    assert cents(ledger.cash_usd()) == 88300
    assert quantity(ledger, "SPY") == pytest.approx(0.0)
    assert cents(ledger.realized_pnl_usd()) == -2150
    assert cents(ledger.dividends_usd()) == 450
    assert cents(ledger.lifetime_income_usd()) == -1700
    assert cents(ledger.net_deposits_usd()) == 90000
    # Nothing is held any more, so equity needs no price and equals the cash.
    assert cents(ledger.equity_usd({})) == 88300


def test_r5_deposits_and_withdrawals_never_count_as_income(ledger):
    """R5: lifetime income stays zero when money only moves in and out."""
    ledger.record_deposit(700.0, "dep-1", ts=T1)
    ledger.record_deposit(300.0, "dep-2", ts=T2)
    ledger.record_withdrawal(250.0, "wd-1", ts=T3)
    assert cents(ledger.cash_usd()) == 75000
    assert cents(ledger.net_deposits_usd()) == 75000
    assert cents(ledger.realized_pnl_usd()) == 0
    assert cents(ledger.dividends_usd()) == 0
    assert cents(ledger.lifetime_income_usd()) == 0


def test_r5_lifetime_income_is_realized_pnl_plus_dividends(ledger):
    """R5: lifetime_income_usd equals realized_pnl_usd + dividends_usd."""
    ledger.record_deposit(1000.0, "dep-1", ts=T1)
    ledger.record_fill("TLT", "buy", 4.0, 90.0, 0.0, "buy-1", ts=T2)
    ledger.record_fill("TLT", "sell", 1.0, 95.25, 0.0, "sell-1", ts=T3)
    ledger.record_dividend("TLT", 2.1, "div-1", ts=T4)
    assert cents(ledger.realized_pnl_usd()) == 525
    assert cents(ledger.dividends_usd()) == 210
    assert cents(ledger.lifetime_income_usd()) == 735


def test_r5_equity_is_cash_plus_market_value_and_needs_every_held_price(ledger):
    """R5: equity = cash + sum(quantity * price); a held symbol missing from prices raises KeyError naming it."""
    ledger.record_deposit(1000.0, "dep-1", ts=T1)
    ledger.record_fill("SPY", "buy", 2.0, 100.0, 0.0, "buy-1", ts=T2)
    ledger.record_fill("GLD", "buy", 3.0, 50.0, 0.0, "buy-2", ts=T3)
    assert cents(ledger.equity_usd({"SPY": 110.0, "GLD": 40.0})) == 65000 + 22000 + 12000
    with pytest.raises(KeyError) as excinfo:
        ledger.equity_usd({"SPY": 110.0})
    assert "GLD" in str(excinfo.value)


def test_r6_refuses_sell_larger_than_holding(ledger):
    """R6: selling more than is held raises ValueError and changes nothing."""
    ledger.record_deposit(1000.0, "dep-1", ts=T1)
    ledger.record_fill("SPY", "buy", 2.0, 100.0, 0.0, "buy-1", ts=T2)
    with pytest.raises(ValueError):
        ledger.record_fill("SPY", "sell", 2.5, 100.0, 0.0, "sell-1", ts=T3)
    with pytest.raises(ValueError):
        ledger.record_fill("QQQ", "sell", 1.0, 100.0, 0.0, "sell-2", ts=T3)
    assert cents(ledger.cash_usd()) == 80000
    assert quantity(ledger, "SPY") == pytest.approx(2.0)
    assert quantity(ledger, "QQQ") == pytest.approx(0.0)


def test_r6_refuses_buy_larger_than_cash(ledger):
    """R6: a buy costing more than the available cash raises ValueError and changes nothing."""
    ledger.record_deposit(100.0, "dep-1", ts=T1)
    with pytest.raises(ValueError):
        ledger.record_fill("SPY", "buy", 3.0, 50.0, 0.0, "buy-1", ts=T2)
    assert cents(ledger.cash_usd()) == 10000
    assert quantity(ledger, "SPY") == pytest.approx(0.0)
    assert ledger.record_fill("SPY", "buy", 2.0, 50.0, 0.0, "buy-2", ts=T2) is True
    assert cents(ledger.cash_usd()) == 0


def test_r6_dry_run_fill_changes_nothing_but_appears_in_activity(ledger):
    """R6: a dry-run fill changes no balance or position and is listed in activity()."""
    ledger.record_deposit(500.0, "dep-1", ts=T1)
    ledger.record_fill("SPY", "buy", 2.0, 100.0, 0.0, "dry-1", ts=T2, dry_run=True)
    assert cents(ledger.cash_usd()) == 50000
    assert quantity(ledger, "SPY") == pytest.approx(0.0)
    assert cents(ledger.realized_pnl_usd()) == 0
    assert ledger.orders_today("2026-11-03") == 0
    flagged = [entry for entry in ledger.activity() if has_dry_run_flag(entry)]
    assert flagged, "the dry-run fill must be listed in activity() with dry_run true"
    assert any("SPY" in json.dumps(entry, default=str) for entry in flagged)


def _summary_ledger(ledger):
    ledger.record_deposit(1000.0, "dep-0", ts=T_OCT)
    ledger.record_fill("SPY", "buy", 10.0, 50.0, 0.0, "buy-0", ts=T_OCT)
    ledger.record_fill("QQQ", "buy", 5.0, 20.0, 0.0, "buy-1", ts=T2)
    ledger.record_fill("SPY", "sell", 4.0, 60.0, 0.75, "sell-1", ts=T4)
    ledger.record_dividend("SPY", 1.2, "div-1", ts=T5)
    ledger.record_deposit(50.0, "dep-1", ts=T6)
    ledger.record_withdrawal(20.0, "wd-1", ts=T7)
    ledger.record_fill("QQQ", "buy", 1.0, 20.0, 0.0, "buy-2", ts=T_DEC)
    ledger.record_dividend("SPY", 9.99, "div-2", ts=T_DEC)
    return ledger.summary("2026-11-01T00:00:00+00:00", "2026-12-01T00:00:00+00:00")


def test_r7_summary_has_documented_keys_and_period_totals(ledger):
    """R7: summary() returns the documented keys with the totals of the period only."""
    summary = _summary_ledger(ledger)
    assert SUMMARY_KEYS <= set(summary)
    assert count(summary["fills"]) == 2
    assert cents(summary["buys_usd"]) == 10000
    # The contract does not say whether sells_usd is before or after the 0.75 fee.
    assert cents(summary["sells_usd"]) in (24000, 23925)
    assert cents(summary["fees_usd"]) == 75
    assert cents(summary["dividends_usd"]) == 120
    assert cents(summary["realized_pnl_usd"]) == 3925
    assert cents(summary["deposits_usd"]) == 5000
    assert cents(summary["withdrawals_usd"]) == 2000


def test_r7_summary_text_contains_the_realized_pnl_figure(ledger):
    """R7: summary()['text'] is a non-empty paragraph that contains the realized P&L figure."""
    summary = _summary_ledger(ledger)
    assert isinstance(summary["text"], str)
    assert summary["text"].strip()
    assert "39.25" in summary["text"]


def test_r7_activity_is_newest_first_and_honours_limit(ledger):
    """R7: activity() lists entries newest first with ts, kind, message, data and honours limit."""
    ledger.log("alpha", "first note", {"n": 1}, ts=T1)
    ledger.log("beta", "second note", {"n": 2}, ts=T2)
    ledger.log("alpha", "third note", {"n": 3}, ts=T3)
    entries = ledger.activity()
    assert [e["message"] for e in entries] == ["third note", "second note", "first note"]
    for entry in entries:
        assert {"ts", "kind", "message", "data"} <= set(entry)
    assert entries[0]["kind"] == "alpha"
    assert entries[0]["ts"].startswith("2026-11-04T15:00:00")
    assert entries[0]["data"]["n"] == 3
    limited = ledger.activity(limit=2)
    assert [e["message"] for e in limited] == ["third note", "second note"]


def test_r7_activity_honours_since_and_kind(ledger):
    """R7: activity() filters by since and by kind."""
    ledger.log("alpha", "first note", None, ts=T1)
    ledger.log("beta", "second note", None, ts=T2)
    ledger.log("alpha", "third note", None, ts=T3)
    since = ledger.activity(since="2026-11-03T00:00:00+00:00")
    assert [e["message"] for e in since] == ["third note", "second note"]
    alpha = ledger.activity(kind="alpha")
    assert [e["message"] for e in alpha] == ["third note", "first note"]
    both = ledger.activity(since="2026-11-03T00:00:00+00:00", kind="alpha")
    assert [e["message"] for e in both] == ["third note"]


def test_r_safe_4_orders_today_counts_real_fills_of_that_day_only(ledger):
    """R-SAFE-4: orders_today(day) counts the non-dry-run fills whose ts starts with that day."""
    ledger.record_deposit(1000.0, "dep-1", ts=T1)
    ledger.record_fill("SPY", "buy", 1.0, 10.0, 0.0, "f-1", ts="2026-11-02T15:10:00+00:00")
    ledger.record_fill("SPY", "buy", 1.0, 10.0, 0.0, "f-2", ts="2026-11-02T18:45:00+00:00")
    ledger.record_fill("SPY", "sell", 1.0, 10.0, 0.0, "f-3", ts="2026-11-03T15:10:00+00:00")
    ledger.record_fill("SPY", "buy", 1.0, 10.0, 0.0, "f-4", ts="2026-11-02T19:00:00+00:00", dry_run=True)
    assert ledger.orders_today("2026-11-02") == 2
    assert ledger.orders_today("2026-11-03") == 1
    assert ledger.orders_today("2026-11-04") == 0
