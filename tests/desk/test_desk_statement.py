"""The monthly statement: its sums must close, and the page must say what it leaves out."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from meowth.desk import app as desk_app
from meowth.desk import record, statement


def at(month: int, day: int, hour: int = 21) -> str:
    return f"2026-{month:02d}-{day:02d}T{hour}:00:00+00:00"


def fill(month, day, side, symbol, amount, gain=0.0, fee=0.0, key="f"):
    return {"kind": "fill", "id": key, "ts": at(month, day, 18), "symbol": symbol, "side": side, "quantity": 1.0, "price": amount,
            "amount_usd": amount, "fee_usd": fee, "realized_usd": gain}


EQUITY = [[at(3, 30), 1000.0], [at(3, 31), 1000.0], [at(4, 1), 1100.0], [at(4, 15), 990.0], [at(4, 30), 1200.0], [at(5, 1), 1250.0]]
ENTRIES = [{"kind": "deposit", "id": "d", "ts": at(4, 15, 22), "amount_usd": 200.0}, {"kind": "withdrawal", "id": "w", "ts": at(4, 20), "amount_usd": 50.0},
           fill(3, 31, "buy", "OLD", 5.0, key="a"), fill(4, 2, "buy", "AAA", 300.0, fee=0.01, key="b"), fill(4, 20, "sell", "B<B", 80.0, 7.5, 0.02, "c")]


def test_the_month_closes_from_first_value_to_last():
    made = statement.make("2026-04", EQUITY, [], ENTRIES, "live", date(2026, 5, 2))
    money = dict(made.money)
    assert made.title == "Meowth, April 2026" and money["Value on Mar 31, 2026"] == "$1,000.00" and money["Value on Apr 30, 2026"] == "$1,200.00"
    assert money["Deposits"] == "$200.00" and money["Withdrawals"] == "$50.00" and money["Gain or loss on investments"] == "+$50.00"  # 1000 + 200 - 50 + 50
    assert money["Fees"] == "$0.03" and money["Gains taken on sales"] == "+$7.50"
    assert money["Largest fall on the way"].startswith("-10.0%") and "Apr 15" in money["Largest fall on the way"]
    assert [row[1:3] for row in made.trades] == [("Sold", "B<B"), ("Bought", "AAA")] and made.trades[1][4] == ""
    assert "One month says little" in made.lead and "S&P" not in made.lead


def test_practice_an_open_month_a_missing_month_and_many_trades():
    made = statement.make("2026-05", EQUITY, [], ENTRIES, "practice", date(2026, 5, 2))
    assert made.title.endswith("so far") and made.notes[0].startswith("Practice money") and made.trades == []
    assert "no daily value" in statement.make("2025-01", EQUITY, [], ENTRIES).lead
    many = [fill(4, 2, "buy", "AAA", 1.0, key=str(n)) for n in range(70)]
    page = statement.as_html(statement.make("2026-04", EQUITY, [], many))
    assert "and 10 earlier ones" in page and statement.months(EQUITY) == ["2026-05", "2026-04", "2026-03"]
    assert statement.months([]) == [] and "No trades" in statement.as_html(statement.make("2026-03", EQUITY, [], []))


def test_a_symbol_cannot_write_into_the_page():
    assert "B&lt;B" in statement.as_html(statement.make("2026-04", EQUITY, [], ENTRIES))


def test_the_window_shows_it_and_saves_a_pdf(opened, tmp_path):
    desk, demo = opened()
    desk.show_page("Reports")
    page = desk.pages["Reports"]
    page.view(True)
    names = statement.months(desk.series[0])
    assert page.month.count() == len(statement.periods(desk.series[0])) > len(names) and page.paper.isVisible() and not page.result.isVisible()
    assert statement.name_of(names[0]) in page.sheet.toPlainText()
    page.month.setCurrentIndex(1)
    assert statement.name_of(names[1]) in page.sheet.toPlainText()
    desk.render_snapshot(desk.read())  # a refresh keeps the chosen month
    assert page.month.currentIndex() == 1
    target = tmp_path / "s.pdf"
    made = page._statement()
    assert desk.save_pdf("x", made.title, statement.as_html(made), str(target)) and target.read_bytes()[:5] == b"%PDF-"
    assert not desk.save_pdf("x", "t", "h", str(tmp_path / "no" / "s.pdf"))
    demo.vanish()
    desk.render_snapshot(desk.read())
    assert page.month.count() > len(names) and page.save.isEnabled()  # still there while Meowth is off
    page.view(False)
    assert not page.paper.isVisible()


def test_a_long_statement_runs_over_pages(qt):
    rows = "".join(f"<p>line {n}</p>" for n in range(200))
    assert desk_app.pdf("t", rows).count(b"/Type /Page\n") >= 3


def test_a_month_the_books_no_longer_reach_gets_no_made_up_figures():
    start = datetime(2025, 1, 2, tzinfo=timezone.utc)
    equity = [[(start + timedelta(days=n)).isoformat(), 1000.0 + (5000 if n >= 20 else 0)] for n in range(200)]
    fills = [{"ts": (start + timedelta(days=60, minutes=n)).isoformat(), "kind": "fill", "id": str(n), "side": "buy", "symbol": "A",
              "amount_usd": 1, "quantity": 1, "price": 1} for n in range(5000)]
    made = statement.make("2025-01", equity, equity, fills, "live", date(2025, 8, 1))
    assert not made.money and not made.trades and "no longer reach back" in made.lead
    assert statement.make("2025-06", equity, equity, fills, "live", date(2025, 8, 1)).money


def test_a_year_adds_up_and_agrees_with_its_months():
    market = [[when, 100.0 + n] for n, (when, _v) in enumerate(EQUITY)]
    late = [*EQUITY, ["2027-01-04T21:00:00+00:00", 1300.0]]
    made = statement.make("2026", late, [*market, [late[-1][0], 107.0]], ENTRIES, "live", date(2027, 1, 5))
    money = dict(made.money)
    assert made.title == "Meowth, 2026" and money["Value on Mar 30, 2026"] == "$1,000.00" and money["Value on May 1, 2026"] == "$1,250.00"
    assert money["Gain or loss on investments"] == "+$100.00"  # 1000 + 200 - 50 + 100
    assert [row[0] for row in made.by_month] == ["March 2026", "April 2026", "May 2026"] and len(made.trades) == 3
    grown = 1.0
    for name, mine, _market in record.work_out(late, [], ENTRIES).months:
        grown *= 1 + mine if name.startswith("2026") else 1
    assert made.lead.startswith(f"Meowth: {record.percent(grown - 1)}.") and "One year is still too short" in made.lead
    page = statement.as_html(made)
    assert "Month by month" in page and "Month by month" not in statement.as_html(statement.make("2026-04", EQUITY, [], ENTRIES))
    after = dict(statement.make("2027", late, [], ENTRIES, "live", date(2027, 1, 5)).money)
    assert after["Value on May 1, 2026"] == "$1,250.00" and after["Gain or loss on investments"] == "+$50.00"  # starts where the year before ended
    assert statement.periods(late) == ["2027-01", "2026-05", "2026-04", "2026-03", "2027", "2026"]
    assert statement.make("2026", EQUITY, [], ENTRIES, "live", date(2026, 5, 2)).title == "Meowth, 2026 so far"
    assert "No trades in this year" in statement.as_html(statement.make("2027", late, [], ENTRIES))
