"""Performance and trades, checked by hand-worked sums and against the real books."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from meowth.desk import record
from meowth.ledger import Ledger


def day(n, hour=21):
    return f"2026-03-{n:02d}T{hour:02d}:00:00+00:00"


def flow(n, amount, hour=18):
    return {"ts": day(n, hour), "kind": "deposit" if amount > 0 else "withdrawal", "id": f"f{n}", "amount_usd": abs(amount)}


def test_growth_without_money_moving_is_the_plain_product():
    done = record.work_out([[day(2), 100], [day(3), 110], [day(4), 99]], [[day(2), 100], [day(3), 105], [day(4), 105]], [])
    assert [round(v, 6) for _d, v in done.mine] == [0, 0.1, -0.01]
    assert [round(v, 6) for _d, v in done.market] == [0, 0.05, 0.05]
    drop = record.worst_drop(done.mine)
    assert (round(drop[0], 6), drop[1].day, drop[2].day) == (-0.1, 3, 4)


def test_a_deposit_or_withdrawal_is_not_a_gain_or_a_loss():
    done = record.work_out([[day(2), 100], [day(3), 300], [day(4), 150]], [], [flow(3, 200), flow(4, -150)])
    assert [round(v, 9) for _d, v in done.mine] == [0, 0, 0]


def test_growth_with_a_deposit_counts_the_money_for_the_time_it_was_there():
    done = record.work_out([[day(2), 100], [day(3), 206]], [], [flow(3, 100, 9)])  # there for 12 of the 24 hours
    assert done.mine[-1][1] == pytest.approx(6 / 150)


def test_a_large_deposit_does_not_water_down_the_markets_day(tmp_path):
    """The books buy the comparison's units at the price of the next snapshot, so the money earns nothing before it."""
    with Ledger(tmp_path / "l.db") as books:
        books.record_deposit(100, "a", ts=day(1))
        books.sync_benchmark(50.0)
        books.record_snapshot("2026-03-02", 100, 0, books.benchmark_usd(50.0), ts=day(2))
        books.record_deposit(5000, "b", ts=day(3, 18))
        books.sync_benchmark(55.0)
        books.record_snapshot("2026-03-03", 5100, 0, books.benchmark_usd(55.0), ts=day(3))
        done = record.work_out(books.series("equity"), books.series("benchmark"), books.entries())
    assert done.market[-1][1] == pytest.approx(0.10) and done.mine[-1][1] == pytest.approx(0)


def test_money_before_the_first_or_after_the_last_day_does_not_count():
    done = record.work_out([[day(3), 100], [day(4), 101]], [], [flow(2, 100), flow(3, 100, 18), flow(5, 70)])
    assert done.mine[-1][1] == pytest.approx(0.01)


def test_an_empty_account_is_left_out_and_said():
    done = record.work_out([[day(2), 0], [day(3), 100], [day(4), 110]], [], [flow(3, 100)])
    assert done.skipped == 1 and done.mine[-1][1] == pytest.approx(0.1) and "1 day was left out" in record.verdict(done)


def test_a_gap_in_the_market_line_ends_the_comparison_instead_of_guessing():
    done = record.work_out([[day(2), 100], [day(3), 110], [day(4), 120]], [[day(2), 100], [day(4), 101]], [])
    assert record.tiles(done)[1][1] == "not known" and record.tiles(done)[2][1] == "not known"
    assert record.month_rows(done)[0][3][0] == "not known"


def test_months_multiply_to_the_whole():
    points = [[f"2026-0{m}-{d:02d}T21:00:00+00:00", 100 + m * 7 + d] for m in (1, 2, 3) for d in (5, 15, 25)]
    done = record.work_out(points, points, [])
    whole = 1.0
    for _name, mine, market in done.months:
        whole *= 1 + mine
        assert mine == market
    assert whole - 1 == pytest.approx(done.mine[-1][1]) and [m[0] for m in done.months] == ["2026-03", "2026-02", "2026-01"]


def test_no_yearly_rate_from_a_few_weeks():
    short = record.work_out([[day(2), 100], [day(30), 130]], [], [])
    assert "far too short" in record.verdict(short) and "a year." not in record.verdict(short)
    years = record.work_out([["2024-01-01T21:00:00+00:00", 100], ["2026-01-01T21:00:00+00:00", 121]], [], [])
    assert "+10.0% a year" in record.verdict(years)


@pytest.mark.parametrize("junk", [None, [], [[None, 1]], [["x", 2], [day(1), "3"]], [[day(1), float("nan")]], [5, "ab"]])
def test_unreadable_history_shows_nothing_instead_of_failing(junk):
    done = record.work_out(junk, junk, junk)
    assert record.tiles(done) == [] and record.month_rows(done) == [] and record.trade_rows(junk) == []


def test_the_books_give_trades_and_a_taken_back_fill_is_not_one(tmp_path):
    with Ledger(tmp_path / "l.db") as books:
        books.record_deposit(1000, "d", ts=day(1))
        books.record_fill("AAA", "buy", 2, 100, 0, "b1", ts=day(2))
        books.record_fill("AAA", "buy", 1, 110, 0, "wrong", ts=day(3))
        books.reverse_fill("wrong", ts=day(4))
        books.record_fill("AAA", "sell", 2, 130, 0.5, "s1", ts=day(5))
        books.record_fill("AAA", "buy", 1, 120, 0, "transfer-AAA-x", ts=day(6))
        books.record_fill("BBB", "buy", 1, 10, 0, "practice", ts=day(6), dry_run=True)
        books.record_dividend("AAA", 1.25, "v", ts=day(7))
        entries = books.entries()
        assert len(books.entries(2)) == 2 and books.entries(2) == entries[-2:] and books.entries(0) == []
        with pytest.raises(ValueError):
            books.entries(-1)
    assert "practice" not in {e["id"] for e in entries}
    rows = record.trade_rows(entries, "AAA")
    assert [r[1][0] for r in rows] == ["Moved in", "Sold", "Bought"] and rows[1][6][0] == "+$59.50"
    text = record.story(entries, "AAA", datetime(2026, 3, 16, 22, tzinfo=timezone.utc))
    assert text == "AAA: held since Mar 6, 2026 (10 days). 2 buys and 1 sale in the books. Its sales so far: +$59.50. Dividends: $1.25."
    assert "no trade" in record.story(entries, "CCC")


def _books(tmp_path, *steps):
    with Ledger(tmp_path / "l.db") as books:
        for what, stamp, value in steps:
            if what == "deposit":
                books.record_deposit(value, stamp, ts=stamp)
            else:
                books.sync_benchmark(50.0)
                books.record_snapshot(stamp[:10], value, 0, books.benchmark_usd(50.0), ts=stamp)
        return record.work_out(books.series("equity"), books.series("benchmark"), books.entries())


def test_a_deposit_booked_in_the_round_of_a_snapshot_is_not_taken_off_twice(tmp_path):
    """A snapshot is dated when its round began; the deposit found in that round carries a later time."""
    done = _books(tmp_path, ("deposit", "2026-03-01T14:00:03.460000+00:00", 500), ("snap", "2026-03-01T14:00:03+00:00", 500),
                  ("snap", "2026-03-02T14:00:00+00:00", 505), ("deposit", "2026-03-03T14:00:02+00:00", 1000),
                  ("snap", "2026-03-03T14:00:00+00:00", 1505), ("snap", "2026-03-04T14:00:00+00:00", 1505))
    assert done.mine[-1][1] == pytest.approx(0.01) and done.market[-1][1] == pytest.approx(0)
    assert record.worst_drop(done.mine)[0] == 0


def test_a_deposit_booked_just_after_a_snapshot_still_counts_for_the_next_one(tmp_path):
    done = _books(tmp_path, ("deposit", "2026-03-01T13:00:00+00:00", 500), ("snap", "2026-03-01T14:00:00+00:00", 500),
                  ("deposit", "2026-03-01T14:05:00+00:00", 1000), ("snap", "2026-03-02T14:00:00+00:00", 1500))
    assert done.mine[-1][1] == pytest.approx(0) and done.market[-1][1] == pytest.approx(0)


def test_days_before_the_oldest_entry_are_left_out_when_entries_were_cut(monkeypatch):
    monkeypatch.setattr(record, "ENTRIES_KEPT", 1)
    done = record.work_out([[day(2), 100], [day(3), 200], [day(5), 300], [day(6), 303]], [], [flow(4, 100)])
    assert done.mine[-1][1] == pytest.approx(0.01) and len(done.mine) == 2


def test_the_trades_file_has_dates_and_blanks_where_a_spreadsheet_expects_them():
    fill = {"kind": "fill", "id": "f", "ts": day(2), "symbol": "SPY", "side": "buy", "quantity": 1.0, "price": 5.0, "amount_usd": 5.0, "realized_usd": 0}
    line = record.model.as_csv(record.TRADE_COLUMNS, record.trade_rows([fill])).splitlines()[1].split(",")
    assert line[0].startswith("2026-03-0") and ":" in line[0] and line[1:] == ["Bought", "SPY", "1.0", "5.0", "5.0", ""]
    ranked = record.model.as_csv(record.model.RANK_COLUMNS, record.model.rank_rows({"ranking": {"rows": [{"symbol": "NEW", "returns": {}}]}}))
    assert "too new" in ranked and "-99" not in ranked


def test_a_gain_before_a_large_withdrawal_is_not_measured_against_what_was_left():
    start = datetime(2026, 12, 10, tzinfo=timezone.utc)
    equity = [[start.isoformat(), 1000.0], [(start + timedelta(days=1)).isoformat(), 40.0]]
    out = [{"ts": (start + timedelta(hours=1)).isoformat(), "kind": "withdrawal", "id": "w", "amount_usd": 980.0}]
    assert 0.02 <= record.work_out(equity, equity, out).mine[-1][1] < 0.05
