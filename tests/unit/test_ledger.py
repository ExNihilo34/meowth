import sqlite3

import pytest

from meowth.ledger import Ledger


def test_money_flow_to_the_cent(ledger):
    assert ledger.record_deposit(2000.0, "d1") is True
    assert ledger.record_fill("SPY", "buy", 10, 50.0, 1.0, "b1") is True      # cost 501
    assert ledger.record_fill("SPY", "buy", 10, 70.0, 1.0, "b2") is True      # cost 701, basis 1202
    assert ledger.cash_usd() == pytest.approx(2000 - 501 - 701)
    position = ledger.positions()["SPY"]
    assert position["quantity"] == pytest.approx(20)
    assert position["cost_basis_usd"] == pytest.approx(1202.0)
    assert position["avg_cost"] == pytest.approx(60.1)
    assert ledger.record_fill("SPY", "sell", 5, 80.0, 0.5, "s1") is True       # proceeds 399.5, cost out 300.5
    assert ledger.realized_pnl_usd() == pytest.approx(99.0)
    assert ledger.positions()["SPY"]["cost_basis_usd"] == pytest.approx(901.5)
    assert ledger.record_dividend("SPY", 2.25, "div1") is True
    assert ledger.dividends_usd() == pytest.approx(2.25)
    assert ledger.lifetime_income_usd() == pytest.approx(101.25)
    assert ledger.record_withdrawal(100.0, "w1") is True
    assert ledger.net_deposits_usd() == pytest.approx(1900.0)
    cash = 2000 - 501 - 701 + 399.5 + 2.25 - 100
    assert ledger.cash_usd() == pytest.approx(cash)
    assert ledger.equity_usd({"SPY": 90.0}) == pytest.approx(cash + 15 * 90.0)
    assert ledger.lifetime_income_usd() == pytest.approx(101.25)  # deposits and withdrawals never count


def test_selling_everything_removes_the_position_and_its_basis(ledger):
    ledger.record_deposit(100.0, "d")
    ledger.record_fill("TLT", "buy", 3, 33.33, 0.0, "b")
    ledger.record_fill("TLT", "sell", 3, 30.0, 0.0, "s")
    assert ledger.positions() == {}
    assert ledger.realized_pnl_usd() == pytest.approx(90.0 - 99.99)
    assert ledger.cash_usd() == pytest.approx(100 - 99.99 + 90)


def test_idempotent_by_external_id(ledger):
    assert ledger.record_deposit(100.0, "d1") is True
    assert ledger.record_deposit(100.0, "d1") is False
    assert ledger.cash_usd() == 100.0
    with pytest.raises(ValueError):
        ledger.record_deposit(101.0, "d1")
    assert ledger.record_fill("SPY", "buy", 1, 10.0, 0.0, "f1") is True
    assert ledger.record_fill("SPY", "buy", 1, 10.0, 0.0, "f1") is False
    with pytest.raises(ValueError):
        ledger.record_fill("SPY", "buy", 2, 10.0, 0.0, "f1")
    assert ledger.record_dividend("SPY", 1.0, "v1") is True
    assert ledger.record_dividend("SPY", 1.0, "v1") is False
    with pytest.raises(ValueError):
        ledger.record_dividend("SPY", 2.0, "v1")
    assert ledger.record_withdrawal(5.0, "w1") is True
    assert ledger.record_withdrawal(5.0, "w1") is False
    assert ledger.cash_usd() == pytest.approx(100 - 10 + 1 - 5)


def test_survives_reopen(tmp_path):
    path = tmp_path / "book.db"
    first = Ledger(path)
    first.record_deposit(250.0, "d1")
    first.record_fill("GLD", "buy", 2, 100.0, 0.0, "f1")
    first.close()
    second = Ledger(path)
    assert second.cash_usd() == 50.0 and second.positions()["GLD"]["quantity"] == 2.0
    assert second.record_deposit(250.0, "d1") is False
    second.close()


def test_refuses_oversell_overbuy_and_bad_numbers(ledger):
    ledger.record_deposit(100.0, "d")
    with pytest.raises(ValueError):
        ledger.record_fill("SPY", "buy", 1, 100.0, 0.01, "too-much")
    ledger.record_fill("SPY", "buy", 1, 50.0, 0.0, "ok")
    with pytest.raises(ValueError):
        ledger.record_fill("SPY", "sell", 1.5, 50.0, 0.0, "oversell")
    with pytest.raises(ValueError):
        ledger.record_fill("QQQ", "sell", 1, 50.0, 0.0, "not-held")
    with pytest.raises(ValueError):
        ledger.record_withdrawal(51.0, "w")
    for bad in (float("nan"), float("inf"), -1.0, 0.0, "5", None):
        with pytest.raises(ValueError):
            ledger.record_deposit(bad, f"bad-{bad}")
        with pytest.raises(ValueError):
            ledger.record_fill("SPY", "buy", bad, 10.0, 0.0, f"badq-{bad}")
        with pytest.raises(ValueError):
            ledger.record_fill("SPY", "buy", 1, bad, 0.0, f"badp-{bad}")
    with pytest.raises(ValueError):
        ledger.record_fill("SPY", "hold", 1, 10.0, 0.0, "side")
    with pytest.raises(ValueError):
        ledger.record_fill("SPY", "buy", 1, 10.0, -1.0, "fee")
    assert ledger.cash_usd() == 50.0


def test_dry_run_fill_changes_nothing_but_is_logged(ledger):
    ledger.record_deposit(100.0, "d")
    assert ledger.record_fill("SPY", "buy", 100, 500.0, 0.0, "dry1", dry_run=True) is True
    assert ledger.cash_usd() == 100.0 and ledger.positions() == {}
    assert ledger.orders_today(ledger.activity()[0]["ts"][:10]) == 0
    entry = ledger.activity(kind="fill")[0]
    assert entry["data"]["dry_run"] is True and entry["data"]["symbol"] == "SPY"
    # a dry-run id never blocks the real fill with the same id
    assert ledger.record_fill("SPY", "buy", 1, 50.0, 0.0, "dry1") is True
    assert ledger.cash_usd() == 50.0


def test_equity_needs_every_held_price(ledger):
    ledger.record_deposit(100.0, "d")
    ledger.record_fill("EFA", "buy", 1, 10.0, 0.0, "f")
    with pytest.raises(KeyError, match="EFA"):
        ledger.equity_usd({"SPY": 1.0})
    with pytest.raises(ValueError):
        ledger.equity_usd({"EFA": float("nan")})


def test_activity_order_limit_since_kind(ledger):
    ledger.log("note", "one", ts="2026-01-01T10:00:00+00:00")
    ledger.log("alert", "two", {"n": 2}, ts="2026-01-02T10:00:00+00:00")
    ledger.log("note", "three", ts="2026-01-03T10:00:00+00:00")
    rows = ledger.activity()
    assert [row["message"] for row in rows] == ["three", "two", "one"]
    assert set(rows[0]) == {"ts", "kind", "message", "data"} and rows[1]["data"] == {"n": 2}
    assert [row["message"] for row in ledger.activity(limit=2)] == ["three", "two"]
    assert [row["message"] for row in ledger.activity(since="2026-01-02T10:00:00+00:00")] == ["three", "two"]
    assert [row["message"] for row in ledger.activity(kind="note")] == ["three", "one"]
    assert ledger.activity(limit=0) == []
    with pytest.raises(ValueError):
        ledger.activity(limit=-1)


def test_summary_period_totals_and_text(ledger):
    ledger.record_deposit(1000.0, "d", ts="2026-01-02T15:00:00+00:00")
    ledger.record_fill("SPY", "buy", 2, 100.0, 1.0, "b", ts="2026-01-05T15:00:00+00:00")
    ledger.record_fill("SPY", "sell", 1, 120.0, 1.0, "s", ts="2026-01-20T15:00:00+00:00")
    ledger.record_dividend("SPY", 0.5, "v", ts="2026-01-31T23:00:00+00:00")
    ledger.record_fill("SPY", "sell", 1, 130.0, 0.0, "s2", ts="2026-02-03T15:00:00+00:00")
    ledger.record_fill("SPY", "buy", 1, 1.0, 0.0, "dry", ts="2026-01-06T15:00:00+00:00", dry_run=True)
    january = ledger.summary("2026-01-01", "2026-01-31")
    assert january["fills"] == 2
    assert january["buys_usd"] == pytest.approx(200.0) and january["sells_usd"] == pytest.approx(120.0)
    assert january["fees_usd"] == pytest.approx(2.0) and january["dividends_usd"] == pytest.approx(0.5)
    assert january["realized_pnl_usd"] == pytest.approx(120 - 1 - 100.5)
    assert january["deposits_usd"] == pytest.approx(1000.0) and january["withdrawals_usd"] == 0.0
    assert january["start"] == "2026-01-01" and january["end"] == "2026-01-31"
    assert f"{january['realized_pnl_usd']:.2f}" in january["text"] and len(january["text"]) > 40
    february = ledger.summary("2026-02-01T00:00:00+00:00", "2026-02-28T23:59:59+00:00")
    assert february["fills"] == 1 and february["realized_pnl_usd"] == pytest.approx(130 - 100.5)
    with pytest.raises(ValueError):
        ledger.summary("2026-03-01", "2026-01-01")


def test_orders_today_counts_real_fills_of_that_day(ledger):
    ledger.record_deposit(100.0, "d")
    ledger.record_fill("SPY", "buy", 1, 1.0, 0.0, "a", ts="2026-03-02T15:00:00+00:00")
    ledger.record_fill("SPY", "buy", 1, 1.0, 0.0, "b", ts="2026-03-02T16:00:00+00:00")
    ledger.record_fill("SPY", "buy", 1, 1.0, 0.0, "c", ts="2026-03-03T15:00:00+00:00")
    ledger.record_fill("SPY", "buy", 1, 1.0, 0.0, "x", ts="2026-03-02T17:00:00+00:00", dry_run=True)
    assert ledger.orders_today("2026-03-02") == 2 and ledger.orders_today("2026-03-04") == 0


def test_tables_are_append_only(ledger):
    ledger.record_deposit(10.0, "d")
    ledger.log("note", "x")
    ledger.record_snapshot("2026-01-01", 10.0, 0.0, 10.0)
    raw = sqlite3.connect(str(ledger.path))
    try:
        for table in ("entries", "activity", "snapshots"):
            with pytest.raises(sqlite3.DatabaseError):
                raw.execute(f"DELETE FROM {table}")
            with pytest.raises(sqlite3.DatabaseError):
                raw.execute(f"UPDATE {table} SET ts = 'x'")
        assert raw.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    finally:
        raw.close()
    assert ledger._conn.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL
    assert not any(name in dir(ledger) for name in ("delete", "update", "remove"))


def test_snapshots_series_and_benchmark(ledger):
    ledger.record_deposit(400.0, "d")
    assert ledger.sync_benchmark(100.0) == 1 and ledger.sync_benchmark(200.0) == 0
    assert ledger.benchmark_usd(110.0) == pytest.approx(440.0)
    ledger.record_withdrawal(110.0, "w")
    ledger.sync_benchmark(110.0)
    assert ledger.benchmark_usd(110.0) == pytest.approx(330.0)
    assert ledger.record_snapshot("2026-01-01", 400.0, 0.0, 400.0, ts="2026-01-01T21:00:00+00:00") is True
    assert ledger.record_snapshot("2026-01-01", 999.0, 9.0, 9.0) is False
    ledger.record_snapshot("2026-01-02", 410.0, 1.5, 404.0, ts="2026-01-02T21:00:00+00:00")
    assert ledger.series("equity") == [["2026-01-01T21:00:00+00:00", 400.0], ["2026-01-02T21:00:00+00:00", 410.0]]
    assert [point[1] for point in ledger.series("income")] == [0.0, 1.5]
    assert [point[1] for point in ledger.series("benchmark")] == [400.0, 404.0]
    with pytest.raises(ValueError):
        ledger.series("volume")


def test_backup_is_a_readable_copy(ledger, tmp_path):
    ledger.record_deposit(42.0, "d")
    copy = Ledger(ledger.backup(tmp_path / "backups" / "copy.db"))
    assert copy.cash_usd() == 42.0
    copy.close()
