"""When is it time to rebalance? Pure functions with an injected clock, no I/O.

The monthly rebalance runs on the first trading day of the month, between 10:00 and 15:30
New York time, once per month. Trading days are weekdays that are not US stock-market holidays
(the regular full-day closures, computed by rule).
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

NEW_YORK = "America/New_York"
WINDOW_OPEN = time(10, 0)
WINDOW_CLOSE = time(15, 30)
MARKET_OPEN = time(9, 30)
MARKET_CLOSE = time(16, 0)
EARLY_MARKET_CLOSE = time(13, 0)   # the day before Independence Day, the day after Thanksgiving, Christmas Eve
EARLY_WINDOW_CLOSE = time(12, 30)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    last = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


def _observed(day: date) -> date:
    """Exchange rule: Sunday holidays move to Monday, Saturday ones to Friday."""
    if day.weekday() == 6:
        return day + timedelta(days=1)
    if day.weekday() == 5:
        return day - timedelta(days=1)
    return day


def market_holidays(year: int) -> set[date]:
    """Regular full-day US stock-market closures for one year."""
    days = {
        _nth_weekday(year, 1, 0, 3),  # Martin Luther King Jr. Day
        _nth_weekday(year, 2, 0, 3),  # Presidents' Day
        _easter(year) - timedelta(days=2),  # Good Friday
        _last_weekday(year, 5, 0),  # Memorial Day
        _nth_weekday(year, 9, 0, 1),  # Labor Day
        _nth_weekday(year, 11, 3, 4),  # Thanksgiving
    }
    for fixed in (date(year, 1, 1), date(year, 6, 19), date(year, 7, 4), date(year, 12, 25)):
        observed = _observed(fixed)
        # New Year's Day on a Saturday is not observed: the Friday before stays a trading day.
        if observed.year == year:
            days.add(observed)
    return days


def is_trading_day(day: date) -> bool:
    return day.weekday() < 5 and day not in market_holidays(day.year)


def is_early_close(day: date) -> bool:
    """Trading days on which the exchange closes at 13:00 New York time."""
    if not is_trading_day(day):
        return False
    after_thanksgiving = _nth_weekday(day.year, 11, 3, 4) + timedelta(days=1)
    return day in (date(day.year, 7, 3), date(day.year, 12, 24), after_thanksgiving)


def previous_trading_day(day: date) -> date:
    day -= timedelta(days=1)
    while not is_trading_day(day):
        day -= timedelta(days=1)
    return day


def first_trading_day(year: int, month: int) -> date:
    day = date(year, month, 1)
    while not is_trading_day(day):
        day += timedelta(days=1)
    return day


def last_trading_day(year: int, month: int) -> date:
    day = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    while not is_trading_day(day):
        day -= timedelta(days=1)
    return day


def to_new_york(now: datetime) -> datetime:
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(ZoneInfo(NEW_YORK))


def month_key(now: datetime) -> str:
    """YYYY-MM of `now` in New York."""
    return to_new_york(now).strftime("%Y-%m")


def in_rebalance_window(now: datetime) -> bool:
    """A trading day, 10:00 to 15:30 New York time (both ends included; 12:30 on early-close days)."""
    local = to_new_york(now)
    close = EARLY_WINDOW_CLOSE if is_early_close(local.date()) else WINDOW_CLOSE
    return is_trading_day(local.date()) and WINDOW_OPEN <= local.time().replace(tzinfo=None) <= close


def market_is_open(now: datetime) -> bool:
    """Regular trading hours: a trading day, 9:30 to 16:00 New York time (13:00 on early-close days)."""
    local = to_new_york(now)
    close = EARLY_MARKET_CLOSE if is_early_close(local.date()) else MARKET_CLOSE
    return is_trading_day(local.date()) and MARKET_OPEN <= local.time().replace(tzinfo=None) < close


def next_window(after: datetime) -> tuple[datetime, datetime]:
    """(open, close) in UTC of the first trading window that begins after `after`."""
    local = to_new_york(after)
    day = local.date()
    for _ in range(15):  # a window is never more than a long weekend plus holidays away
        if is_trading_day(day):
            opens = datetime.combine(day, WINDOW_OPEN, tzinfo=local.tzinfo)
            if opens > local:
                close = EARLY_WINDOW_CLOSE if is_early_close(day) else WINDOW_CLOSE
                closes = datetime.combine(day, close, tzinfo=local.tzinfo)
                return opens.astimezone(timezone.utc), closes.astimezone(timezone.utc)
        day += timedelta(days=1)
    raise ValueError("no trading window found")  # pragma: no cover - cannot happen with the real calendar


def approval_good_until(given: datetime) -> datetime:
    """An approval is good until the close of the next trading window that begins after it was given."""
    return next_window(given)[1]


def new_york_day(now: datetime) -> date:
    return to_new_york(now).date()


def monthly_run_due(now: datetime, done_month: str | None) -> bool:
    """True while this month's rebalance is not finished and `now` is inside the window.

    Unlike rebalance_due this holds on ANY trading day of the month, so a PC that was off on
    the first trading day catches up on the next one. `done_month` is the YYYY-MM (New York) of
    the last rebalance that finished.
    """
    if done_month is not None and done_month >= month_key(now):
        return False
    return in_rebalance_window(now)


REOPEN_FLOOR_USD = 25.0  # 1.7.2: less idle cash than this never reopens a finished month


def finished_month_reopens(idle_cash_usd: float, new_money_usd: float, min_trade_usd: float) -> bool:
    """1.7.2: should a month whose rebalance has FINISHED be opened again by itself?

    Asked by the loop inside the trading window, only while the month is 'done' (never after an owner
    liquidation, never while Stop or a halt is on). All three figures are dollars:
      idle_cash_usd   cash in Meowth's books right now (in live mode: the broker's buying power)
      new_money_usd   deposits minus withdrawals recorded SINCE the month was marked finished
      min_trade_usd   the owner's "differences smaller than this are not traded" setting
    True = the month is reopened and the normal rebalance (sells and buys, every limit, approvals) runs again
    from the pot as it is now. The loop asks again only after the cash figure has moved by min_trade_usd,
    so an answer of True can never spin.
    """
    # The owner's rule, in his words on 2026-11-24: "Any idle cash with a higher floor." (typed in by Claude;
    # the floor of 25 USD is the figure Claude had named, see REOPEN_FLOOR_USD). new_money_usd is not used.
    return idle_cash_usd >= max(REOPEN_FLOOR_USD, min_trade_usd)


def rebalance_due(now: datetime, last_rebalance_month: str | None) -> bool:
    """True when the monthly rebalance should start now.

    `now` is the injected clock (timezone-aware; naive values are taken as UTC).
    `last_rebalance_month` is the YYYY-MM (New York) of the last rebalance that was started, or None.
    """
    local = to_new_york(now)
    if last_rebalance_month is not None and last_rebalance_month >= local.strftime("%Y-%m"):
        return False
    if local.date() != first_trading_day(local.year, local.month):
        return False
    return in_rebalance_window(now)


# --------------------------------------------------------------------------- 1.6.0: sessions outside regular hours

PRE_MARKET_OPEN = time(7, 0)      # Robinhood: pre-market 7:00 to 9:30, after-hours 16:00 to 20:00,
AFTER_HOURS_CLOSE = time(20, 0)   # overnight 20:00 to 7:00 (New York time)
OFF_HOURS = {"pre": "extended_hours", "after": "extended_hours", "overnight": "all_day_hours"}


def session(now: datetime) -> str:
    """Which Robinhood stock session `now` falls in: 'regular', 'pre', 'after', 'overnight' or 'closed'.

    Deliberately narrow: pre-market and after-hours only on trading days (no after-hours on an early-close
    day); overnight only from 20:00 on a trading day or a Sunday into a trading day. Anything else is
    'closed', so a doubtful hour is never traded.
    """
    local = to_new_york(now)
    day, clock = local.date(), local.time().replace(tzinfo=None)
    if is_trading_day(day):
        early = is_early_close(day)
        if MARKET_OPEN <= clock < (EARLY_MARKET_CLOSE if early else MARKET_CLOSE):
            return "regular"
        if PRE_MARKET_OPEN <= clock < MARKET_OPEN:
            return "pre"
        if not early and MARKET_CLOSE <= clock < AFTER_HOURS_CLOSE:
            return "after"
    if clock >= AFTER_HOURS_CLOSE:
        evening, morning = day, day + timedelta(days=1)
    elif clock < PRE_MARKET_OPEN:
        evening, morning = day - timedelta(days=1), day
    else:
        return "closed"
    if is_trading_day(morning) and (is_trading_day(evening) or evening.weekday() == 6):
        return "overnight"
    return "closed"


def off_hours_session(now: datetime) -> str | None:
    """The `market_hours` value an order placed now outside regular hours carries, or None (regular or closed)."""
    return OFF_HOURS.get(session(now))
