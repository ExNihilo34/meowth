"""One month, or one year, on one page: what the account was worth, what it earned, every trade. Figures come from Meowth's own books.

No Qt, no network. The same page is shown in the window and saved as a PDF.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from html import escape
from typing import Any

from ..util import money
from . import model, record

MOST_TRADES = 60


@dataclass
class Statement:
    month: str  # YYYY-MM, or YYYY for a whole year
    title: str
    lead: str
    money: list[tuple[str, str]] = field(default_factory=list)
    trades: list[tuple[str, ...]] = field(default_factory=list)  # day, what, symbol, amount, gain on sale
    more: int = 0
    by_month: list[tuple[str, ...]] = field(default_factory=list)  # a year only: month, Meowth, S&P 500, difference
    notes: list[str] = field(default_factory=list)


def _day(moment: datetime) -> date:
    return moment.astimezone().date()


def name_of(month: str) -> str:
    if len(month) == 4:
        return f"all of {month}"
    return f"{date(int(month[:4]), int(month[5:]), 1):%B %Y}"


def months(equity: Any) -> list[str]:
    """Every month with a daily value, newest first."""
    return sorted({_day(when).isoformat()[:7] for when, _value in record._timed(equity)}, reverse=True)


def periods(equity: Any) -> list[str]:
    """The months, then the years they belong to, both newest first."""
    names = months(equity)
    return names + sorted({name[:4] for name in names}, reverse=True)


def _grown(done: record.Record, first: int, last: int) -> tuple[float, float | None] | None:
    """Growth from one daily value to another, for Meowth and for the S&P 500 (None when it was not known all along)."""
    if not 0 <= first < last < len(done.mine):
        return None

    def between(line: list[tuple[date, float]]) -> float | None:
        return (1 + line[last][1]) / (1 + line[first][1]) - 1 if line[first][1] > -1 else None

    mine = between(done.mine)
    return None if mine is None else (mine, between(done.market) if len(done.market) == len(done.mine) else None)


def make(month: str, equity: Any, benchmark: Any, entries: Any, mode: str = "", today: date | None = None) -> Statement:
    points = record._timed(equity)
    inside = [n for n, (when, _v) in enumerate(points) if _day(when).isoformat().startswith(month)]
    whole_year, word = len(month) == 4, "year" if len(month) == 4 else "month"
    open_month = (today or date.today()).isoformat().startswith(month)
    made = Statement(month, f"Meowth, {month if whole_year else name_of(month)}" + (" so far" if open_month else ""), "")
    if mode and mode != "live":
        made.notes.append("Practice money: no real order was placed.")
    if not inside:
        made.lead = f"There is no daily value for this {word}."
        return made
    first, last = max(0, inside[0] - 1), inside[-1]  # a month starts from the last value of the month before
    done = record.work_out(equity, benchmark, entries)
    cut = len(points) - len(done.mine) if done.mine else 0
    if done.mine and first < cut:  # deposits of that time are not in the answer: any figure would be a guess
        made.lead = (f"Meowth gives this window its latest {record.ENTRIES_KEPT:,} entries, and they no longer reach back to the start of this {word}, "
                     "so no statement can be made here. Any days, on this page, still covers it.")
        return made
    grown = _grown(done, first - cut, last - cut) if whole_year else next(((a, b) for name, a, b in done.months if name == month), None)
    if grown is None:
        made.lead = "Two days of history are needed before there is anything to compare."
    else:
        mine, market = grown
        made.lead = f"Meowth: {record.percent(mine)}."
        if market is not None:
            gap = (mine - market) * 100
            against = "level with it" if abs(gap) < 0.05 else f"{abs(gap):.1f} points {'ahead' if gap > 0 else 'behind'}"
            made.lead = f"Meowth: {record.percent(mine)}. S&P 500: {record.percent(market)}. That is {against}."
        made.lead += " One year is still too short to judge the rule." if whole_year else " One month says little about the rule."
        if whole_year:
            made.by_month = [tuple(text for text, _value in row) for row in reversed(record.month_rows(done)) if row[0][1].startswith(month)]
    (began, start), (ended, end) = points[first], points[last]
    flows = [(when, amount) for when, amount in record._settle(points, record._flows(entries)) if began < when <= ended]
    put_in, taken = sum(a for _w, a in flows if a > 0), -sum(a for _w, a in flows if a < 0)
    earned = end - start - put_in + taken
    made.money = [(f"Value on {model.day_words(_day(began), True)}", money(start))]
    made.money += [("Deposits", money(put_in)), ("Withdrawals", money(taken)), ("Gain or loss on investments", model.signed(earned)),
                   (f"Value on {model.day_words(_day(ended), True)}", money(end))]
    if done.mine and grown is not None:
        fall, top, bottom = record.worst_drop(done.mine[max(0, first - cut):last + 1 - cut])
        made.money.append(("Largest fall on the way", "none" if fall == 0 else
                           f"{record.percent(fall)} ({model.day_words(top)} to {model.day_words(bottom)})"))
    fills = []
    for fill in record.trades(entries):
        try:
            when = _day(record.parse_ts(fill.get("ts")))
        except (TypeError, ValueError):
            continue
        if when.isoformat().startswith(month):
            fills.append((when, fill))
    sales = sum(model._num(f.get("realized_usd")) for _w, f in fills if f.get("side") == "sell")
    if any(f.get("side") == "sell" for _w, f in fills):
        made.money.insert(5, ("Gains taken on sales", model.signed(sales)))
    made.money.append(("Fees", money(sum(model._num(f.get("fee_usd")) for _w, f in fills))))
    for when, fill in fills[:MOST_TRADES]:
        sell = fill.get("side") == "sell"
        what = "Sold" if sell else "Moved in" if str(fill.get("id") or "").startswith("transfer-") else "Bought"
        made.trades.append((model.day_words(when), what, str(fill.get("symbol") or "?"), money(model._num(fill.get("amount_usd"))),
                            model.signed(model._num(fill.get("realized_usd"))) if sell else ""))
    made.more = max(0, len(fills) - MOST_TRADES)
    made.notes.append("From Meowth's own books. Meowth cannot tell a dividend from a deposit, so dividends are counted as deposits here. "
                      "For taxes, use the documents Robinhood sends you.")
    return made


def as_html(made: Statement, ink: str = "#111111", soft: str = "#555555", accent: str = "#b34700") -> str:
    """The page. The default colours are for paper."""
    def table(rows: list[tuple[str, ...]], right: tuple[int, ...], strong: int = -1, head: tuple[str, ...] = ()) -> str:
        def cell(number: int, text: str, tag: str) -> str:
            style = f"color:{soft if tag == 'th' or (number == 0 and not head) else ink}; font-weight:{700 if number == strong and tag == "td" else 400}"
            return f'<{tag} align="{"right" if number in right else "left"}" style="{style}">{escape(text)}</{tag}>'

        body = ("<tr>" + "".join(cell(n, t, "th") for n, t in enumerate(head)) + "</tr>") if head else ""
        body += "".join("<tr>" + "".join(cell(n, t, "td") for n, t in enumerate(row)) + "</tr>" for row in rows)
        return f'<table cellspacing="0" cellpadding="5" width="100%">{body}</table>'

    word = "year" if len(made.month) == 4 else "month"
    parts = [f'<h2 style="color:{accent}">{escape(made.title)}</h2>', f'<p style="color:{ink}; margin-bottom:12px"><b>{escape(made.lead)}</b></p>']
    if made.money:
        parts.append(table([tuple(row) for row in made.money], (1,), 1))
        if made.by_month:
            parts.append(f'<h3 style="color:{ink}">Month by month</h3>')
            parts.append(table(made.by_month, (1, 2, 3), 0, record.MONTH_COLUMNS))
        parts.append(f'<h3 style="color:{ink}">Trades</h3>')
        if made.trades:
            parts.append(table(made.trades, (3, 4), 2, ("Day", "What", "Symbol", "Amount", "Gain on sale")))
        else:
            parts.append(f'<p style="color:{soft}">No trades in this {word}.</p>')
        if made.more:
            parts.append(f'<p style="color:{soft}">and {made.more} earlier ones: Performance, Save trades as CSV, has all of them.</p>')
    parts += [f'<p style="color:{soft}">{escape(note)}</p>' for note in made.notes]
    return "".join(parts)
