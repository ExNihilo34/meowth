"""How Meowth has done, worked out from its own books. No Qt, no network, nothing guessed.

Growth is time-weighted: money you add or take out is not a gain or a loss. The S&P 500 line is treated in exactly the
same way (the same deposits, held in the index fund), so the two can be compared.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ..util import money, parse_ts
from . import model

YEAR = 365.25
FEW_DAYS = 365  # under a year of days, no yearly rate is shown: it would be a guess made of noise


SAME_ROUND = timedelta(minutes=10)
ENTRIES_KEPT = 5000  # dashboard.MAX_ENTRIES


@dataclass
class Record:
    """`mine` and `market`: [(day, growth since the start)], 0.05 = 5%."""

    mine: list[tuple[date, float]] = field(default_factory=list)
    market: list[tuple[date, float]] = field(default_factory=list)
    months: list[tuple[str, float, float | None]] = field(default_factory=list)  # (YYYY-MM, Meowth, S&P 500)
    skipped: int = 0  # steps left out because their money cannot be told from their growth

    @property
    def days(self) -> int:
        return (self.mine[-1][0] - self.mine[0][0]).days if len(self.mine) > 1 else 0


def _timed(series: Any) -> list[tuple[datetime, float]]:
    out = []
    for item in series or []:
        try:
            when, value = parse_ts(item[0]), item[1]
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and abs(value) < 1e15:
            out.append((when, float(value)))
    return sorted(out, key=lambda point: point[0])


def _flows(entries: Any) -> list[tuple[datetime, float]]:
    out = []
    for entry in entries or []:
        if isinstance(entry, dict) and entry.get("kind") in ("deposit", "withdrawal"):
            try:
                amount = model._num(entry.get("amount_usd"))
                out.append((parse_ts(entry.get("ts")), amount if entry["kind"] == "deposit" else -amount))
            except (TypeError, ValueError):
                continue
    return out


def _step(before: float, after: float, flow: float, working: float) -> float | None:
    """Growth of one step. `working` = the money that moved, each amount times the share of the step it was there for."""
    base = before + working
    if before <= 0.005 or base <= 0.005:
        return None
    return (after - before - flow) / base


def _settle(points: list[tuple[datetime, float]], flows: list[tuple[datetime, float]]) -> list[tuple[datetime, float]]:
    """The flows, each dated no later than the first snapshot that holds its money.

    A snapshot carries the time its round began, so money booked earlier in that same round is dated seconds AFTER a
    snapshot that already counts it. The times cannot tell; the size can: whichever reading leaves the smaller jump.
    """
    out = []
    for when, amount in flows:
        spot = next((n for n in range(len(points) - 1, -1, -1) if points[n][0] < when), None)
        if spot is not None and when - points[spot][0] <= SAME_ROUND:
            value, counted, not_yet = points[spot][1], 0.0, 0.0
            if spot:
                step = value - points[spot - 1][1]
                counted, not_yet = counted + abs(step - amount), not_yet + abs(step)
            if spot + 1 < len(points):
                step = points[spot + 1][1] - value
                counted, not_yet = counted + abs(step), not_yet + abs(step - amount)
            if counted < not_yet:
                when = points[spot][0]
        out.append((when, amount))
    return out


def work_out(equity: Any, benchmark: Any, entries: Any) -> Record:
    points, market = _timed(equity), dict(_timed(benchmark))
    if len(entries or []) >= ENTRIES_KEPT:  # the oldest entries were left out of the answer: money moved before them is unknown
        oldest = min((when for when, _a in _timed([(e.get("ts"), 0) for e in entries if isinstance(e, dict)])), default=None)
        points = [p for p in points if oldest is None or p[0] >= oldest]
    flows, record = _settle(points, _flows(entries)), Record()
    if len(points) < 2:
        return record
    mine_total, market_total, market_ok = 1.0, 1.0, points[0][0] in market
    monthly: dict[str, list[float | None]] = {}
    first = points[0][0].astimezone().date()
    record.mine.append((first, 0.0))
    if market_ok:
        record.market.append((first, 0.0))
    for (start, before), (end, after) in zip(points, points[1:]):
        length = (end - start).total_seconds() or 1.0
        inside = [(when, amount) for when, amount in flows if start < when <= end]
        moved = sum(amount for _when, amount in inside)
        # Money taken out counts for at most half the step: a gain made before a large withdrawal must not be measured
        # against the little that was left after it.
        working = sum(amount * (share if amount > 0 else min(share, 0.5))
                      for amount, share in ((a, (end - when).total_seconds() / length) for when, a in inside))
        day, step = end.astimezone().date(), _step(before, after, moved, working)
        if step is None:
            record.skipped += 1
            step = 0.0
        mine_total *= 1 + step
        record.mine.append((day, mine_total - 1))
        month = monthly.setdefault(day.isoformat()[:7], [1.0, 1.0])
        month[0] *= 1 + step
        if market_ok and start in market and end in market:
            other = _step(market[start], market[end], moved, 0.0) or 0.0  # the books buy its units at the end of the step
            market_total *= 1 + other
            record.market.append((day, market_total - 1))
            month[1] = None if month[1] is None else month[1] * (1 + other)
        else:
            market_ok, month[1] = False, None  # from the first gap on there is nothing honest to compare with
    record.months = [(name, a - 1, None if b is None else b - 1) for name, (a, b) in sorted(monthly.items(), reverse=True)]
    return record


def worst_drop(growth: list[tuple[date, float]]) -> tuple[float, date | None, date | None]:
    """(depth as a negative share, day of the top, day of the bottom) of the largest fall from a high."""
    best, top, worst = -1.0, None, (0.0, None, None)
    for day, value in growth:
        if value > best:
            best, top = value, day
        fall = (1 + value) / (1 + best) - 1
        if fall < worst[0] - 1e-12:
            worst = (fall, top, day)
    return worst


def percent(value: float | None) -> str:
    if value is None:
        return "not known"
    return "0.0%" if abs(value) < 0.0005 else f"{value:+.1%}"


def tone(value: float | None) -> str:
    return "" if value is None or abs(value) < 0.0005 else "good" if value > 0 else "bad"


def tiles(record: Record) -> list[tuple[str, str, str]]:
    """The four figures at the top of the page: (label, value, tone)."""
    if len(record.mine) < 2:
        return []
    mine = record.mine[-1][1]
    whole = len(record.market) == len(record.mine)
    market = record.market[-1][1] if whole else None
    gap = mine - market if market is not None else None
    drop, theirs = worst_drop(record.mine)[0], worst_drop(record.market)[0] if whole else None
    return [
        ("Meowth", percent(mine), tone(mine)), ("S&P 500", percent(market), tone(market)),
        ("Difference", "not known" if gap is None else f"{gap * 100:+.1f} points", tone(gap)),
        ("Worst fall", percent(drop) + ("" if theirs is None else f"  (S&P {percent(theirs)})"), ""),
    ]


def verdict(record: Record) -> str:
    """What these numbers can and cannot tell, in words."""
    if len(record.mine) < 2:
        return "Two days of history are needed before there is anything to compare."
    span = f"{record.days} day{'' if record.days == 1 else 's'} since {model.day_words(record.mine[0][0], True)}"
    text = (f"Over {span}. Deposits and withdrawals are left out of the growth. Meowth cannot tell a dividend from a deposit, "
            "so dividends are left out too and the growth is slightly understated.")
    if record.days < FEW_DAYS:
        text += " That is far too short to tell skill from luck: judge the rule after years, not weeks."
    else:
        text += f" That is {percent((1 + record.mine[-1][1]) ** (YEAR / record.days) - 1)} a year. A few years still cannot prove skill."
    if record.skipped:
        text += f" {record.skipped} day{' was' if record.skipped == 1 else 's were'} left out because the account was empty."
    return text


MONTH_COLUMNS = ("Month", "Meowth", "S&P 500", "Difference")


def month_rows(record: Record) -> list[tuple[model.Cell, ...]]:
    rows = []
    for name, mine, market in record.months:
        gap = None if market is None else mine - market
        rows.append(((f"{date(int(name[:4]), int(name[5:]), 1):%B %Y}", name), (percent(mine), mine),
                     (percent(market), -9.0 if market is None else market),
                     ("not known" if gap is None else f"{gap * 100:+.1f} points", -9.0 if gap is None else gap)))
    return rows


TRADE_COLUMNS = ("When", "What", "Symbol", "Shares", "Price", "Amount", "Gain on sale")


def trades(entries: Any) -> list[dict]:
    """The fills that stand, newest first. A fill that was taken back later is not one of them."""
    rows = [e for e in entries or [] if isinstance(e, dict)]
    undone = {e.get("id") for e in rows if e.get("kind") == "reversal"}
    return [e for e in reversed(rows) if e.get("kind") == "fill" and e.get("id") not in undone]


def trade_rows(entries: Any, symbol: str = "") -> list[tuple[model.Cell, ...]]:
    rows = []
    for fill in trades(entries):
        if symbol and fill.get("symbol") != symbol:
            continue
        try:
            moment = parse_ts(fill.get("ts"))
            when = (f"{model.day_words(moment.astimezone().date(), True)}, {model.clock(moment)}", moment.timestamp())
        except (TypeError, ValueError):
            when = ("", 0.0)
        sell = fill.get("side") == "sell"
        moved = str(fill.get("id") or "").startswith("transfer-")
        gain = model._num(fill.get("realized_usd"))
        amount, price, shares = (model._num(fill.get(k)) for k in ("amount_usd", "price", "quantity"))
        rows.append((when, ("Sold" if sell else "Moved in" if moved else "Bought",) * 2, (str(fill.get("symbol") or "?"),) * 2,
                     (f"{shares:,.4f}", shares), (money(price), price), (money(amount), amount),
                     (model.signed(gain), gain) if sell else ("", 0.0)))
    return rows


def story(entries: Any, symbol: str, now: datetime | None = None) -> str:
    """One holding in a sentence or two: since when, how often traded, what sales have brought in."""
    mine = [f for f in trades(entries) if f.get("symbol") == symbol][::-1]
    if not mine:
        return f"The books hold no trade of {symbol}."
    held, since = 0.0, None
    for fill in mine:
        shares = model._num(fill.get("quantity"))
        if fill.get("side") == "sell":
            held -= shares
            if held <= 1e-6:
                held, since = 0.0, None
        else:
            since = since or fill.get("ts")
            held += shares
    sales = [f for f in mine if f.get("side") == "sell"]
    text = f"{symbol}: "
    if since:
        moment = parse_ts(since)
        days = max(0, ((now or datetime.now(timezone.utc)) - moment).days)
        text += f"held since {model.day_words(moment.astimezone().date(), True)} ({days} day{'' if days == 1 else 's'}). "
    buys = len(mine) - len(sales)
    text += f"{buys} buy{'' if buys == 1 else 's'} and {len(sales) or 'no'} sale{'' if len(sales) < 2 else 's'} in the books."
    if sales:
        text += f" Its sales so far: {model.signed(sum(model._num(f.get('realized_usd')) for f in sales))}."
    paid = sum(model._num(e.get("amount_usd")) for e in entries or [] if isinstance(e, dict) and e.get("kind") == "dividend"
               and e.get("symbol") == symbol)
    return text + (f" Dividends: {money(paid)}." if paid > 0.004 else "")
