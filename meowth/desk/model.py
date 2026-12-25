"""What the window says, worked out from one refresh. No Qt, no network: every function here is plain data in, data out.

A refresh ("snapshot") is what `meowth.window.gather` returns; the money and news helpers of that module are reused,
so the old window and this one can never disagree about a number.
"""

from __future__ import annotations

import csv
import io
import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .. import login_watch
from ..util import money, parse_ts
from ..window import _num, approval_text, hands_free_text, signed

PAGES = ("Overview", "Holdings", "Plan", "Approvals", "Activity", "Performance", "Reports", "News", "Money")
MOVED = {"Fleet chat": "Money"}  # pages of earlier windows, for launchers and memories that still name them
SIGN_IN_SOON = timedelta(hours=48)
RANGES = {"1W": 7, "1M": 31, "3M": 92, "1Y": 366, "All": None}


# ------------------------------------------------------------------------------------------- the one-line verdict


@dataclass(frozen=True)
class Need:
    """One thing the owner should know or do. `level`: 'bad', 'warn' or 'info'. `action`: a key the window knows."""

    level: str
    title: str
    detail: str = ""
    action: str = ""
    button: str = ""


def sign_in_expiry(home: Path) -> datetime | None:
    """When the Robinhood sign-in runs out. Only a time leaves login_watch; nothing from the file is kept."""
    try:
        return login_watch.login_expiry(Path(home) / "data")
    except Exception:  # noqa: BLE001 - a reminder must never break the window
        return None


def day_words(day: date, year: bool = False) -> str:
    """'Fri Dec 25', or 'Dec 25, 2026' where the year matters."""
    return f"{day:%b} {day.day}, {day.year}" if year else f"{day:%a} {day:%b} {day.day}"


def clock(moment: datetime) -> str:
    """'2:17 PM' in the time zone of this PC."""
    local = moment.astimezone()
    return f"{local:%I:%M %p}".lstrip("0")


def when_text(stamp: Any, now: datetime | None = None) -> str:
    """'2:17 PM' for today, 'Fri Dec 25, 2:17 PM' for any other day, '' when there is no time."""
    try:
        moment = stamp if isinstance(stamp, datetime) else parse_ts(stamp)
        local = moment.astimezone()
    except (TypeError, ValueError, OverflowError, OSError):
        return ""
    today = (now or datetime.now(timezone.utc)).astimezone().date()
    return clock(local) if local.date() == today else f"{day_words(local.date())}, {clock(local)}"


def span_words(seconds: float) -> str:
    """'3 days', '5 hours', '12 minutes': the largest unit that fits, never '0 minutes'."""
    seconds = abs(seconds)
    if seconds >= 172800:
        return f"{int(seconds // 86400)} days"
    if seconds >= 7200:
        return f"{int(seconds // 3600)} hours"
    minutes = max(1, int(seconds // 60))
    return f"{minutes} minute{'' if minutes == 1 else 's'}"


def sign_in_words(expiry: datetime | None, now: datetime) -> str:
    if expiry is None:
        return "not known"
    left = (expiry - now).total_seconds()
    if left <= 0:
        return f"ran out {span_words(left)} ago"
    return f"good for {span_words(left)}"


def _lines(value: Any) -> list[str]:
    """`attention` is a list of sentences from the engine; older answers may hold one string."""
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if item]
    return [str(value)] if value else []


def _price_needs(state: dict) -> list[Need]:
    """2.3.0: trouble with the month-end prices the rule needs. Without them nothing is traded, so it must be seen."""
    prices = state.get("prices_info") if isinstance(state.get("prices_info"), dict) else {}
    note = str(prices.get("note") or "")
    if note.startswith("Warning: "):
        note = note.removeprefix("Warning: ").removeprefix("no rebalance: ")
        blocked = prices.get("source") == "broker" or bool(prices.get("stale"))
        return [Need("warn" if blocked else "info", "This month's price history is not complete" if blocked else
                     "The rule uses the price file that came with Meowth", _sentence(note))]
    if prices.get("stale") and state.get("mode") != "live":
        return [Need("info", "The practice prices are old", note)]
    return []


NO_ANSWER = "Meowth is running but gave no figures"


def needs(snapshot: dict, expiry: datetime | None = None, now: datetime | None = None) -> list[Need]:
    """Everything that wants the owner's eye, most urgent first."""
    now = now or datetime.now(timezone.utc)
    if not snapshot.get("ok") and snapshot.get("trouble"):
        return [Need("info", NO_ANSWER, _sentence(snapshot.get("reason")) + " This window keeps asking. The figures here are the last ones "
                     "seen, if any. If this stays for minutes, look at logs\\meowth.log.")]
    if not snapshot.get("ok"):
        return [Need("bad", "Meowth is not running",
                     "Nothing is traded and no safety check runs until it is started. The figures here are the last "
                     "ones seen." if snapshot.get("stale") else
                     str(snapshot.get("reason") or "").replace("Meowth is not running. ", "") or "Start Meowth to see your account.",
                     "start", "Start Meowth")]
    state = snapshot["state"]
    live = state.get("mode") == "live"
    out: list[Need] = []
    if state.get("halted"):
        out.append(Need("bad", "Everything is halted",
                        "Nothing is sent to the broker, no buys and no sells, until you lift the halt. Orders already "
                        "at the broker are not cancelled. " + str(state.get("halt_reason") or ""), "unhalt",
                        "Lift the halt..."))
    if state.get("needs_attention"):
        lines = _lines(state.get("attention"))
        out.append(Need("bad", "Meowth's books and the broker do not agree",
                        ("\n".join(lines) + "\n" if lines else "") + "Buying waits until this is cleared up. Compare with the "
                        "Robinhood app first.", "activity", "See the activity"))
    if state.get("trading_paused"):
        out.append(Need("bad" if live else "warn", "Trading is paused", str(state["trading_paused"])))
    signed_out = False
    if live and expiry is not None:
        when = when_text(expiry, now)
        if expiry <= now:
            if state.get("trading_paused") or any("sign-in ran out" in str(n) for n in state.get("notices") or []):
                signed_out = True
                out.append(Need("bad", "The Robinhood sign-in has run out",
                                f"It ran out {when}. Meowth cannot trade until you sign in again.", "signin",
                                "Sign in again..."))
        elif expiry - now <= SIGN_IN_SOON:
            signed_out = True
            out.append(Need("warn", f"The Robinhood sign-in runs out in {span_words((expiry - now).total_seconds())}",
                            f"It ends {when}. Renew it while you are at the PC and Meowth trades on without a gap.", "signin",
                            "Sign in again..."))
    waiting = len(state.get("pending_approvals") or [])
    if waiting:
        out.append(Need("warn", f"{waiting} order{'' if waiting == 1 else 's'} wait{'s' if waiting == 1 else ''} for your yes",
                        "Nothing is sent for them until you decide.", "approvals", "Review"))
    stuck = [o for o in state.get("open_orders") or [] if isinstance(o, dict) and o.get("stuck")]
    for order in stuck:
        out.append(Need("bad", f"An order for {order.get('symbol')} is stuck",
                        f"{order.get('waiting_for') or 'Its outcome is unknown.'}", "activity", "See the activity"))
    if state.get("stopped"):
        out.append(Need("warn", "Buying is paused", "Meowth keeps what it holds and may still sell. Buys wait until you "
                        "allow them again.", "resume", "Allow buying again"))
    for warning in _lines(state.get("config_warnings")):
        out.append(Need("warn", "A setting cannot take effect", warning))
    for notice in _lines(state.get("notices")):
        if signed_out and "sign-in" in notice:
            continue  # said above, with a button
        out.append(Need("info", "Note from Meowth", notice))
    out.extend(_price_needs(state))
    if state.get("phone_approvals") == "offline":
        out.append(Need("warn", "Approvals by phone are offline", "Meowth cannot reach Discord right now. Decide orders on the "
                        "Approvals page here; Meowth keeps trying to connect."))
    missing = [str(s) for s in state.get("prices_missing") or []]
    if missing:
        names = ", ".join(missing[:6]) + (f" and {len(missing) - 6} more" if len(missing) > 6 else "")
        out.append(Need("info", "Some prices are missing", f"No current price for {names}: shown at what you paid."))
    rank = {"bad": 0, "warn": 1, "info": 2}
    return sorted(out, key=lambda need: rank[need.level])


def calls(snapshot: dict, items: list[Need]) -> set[str]:
    """What the taskbar button may flash for, by lasting names: one entry per waiting order and per kind of trouble.

    Titles are not used where a button names the kind: "runs out in 47 hours" would otherwise be news every hour.
    """
    state = snapshot.get("state") or {}
    orders = {f"order {i.get('id')}" for i in state.get("pending_approvals") or [] if isinstance(i, dict)} if snapshot.get("ok") else set()
    return orders | {n.action or n.title for n in items if n.level in ("bad", "warn") and n.action != "approvals"}


def headline(snapshot: dict, items: list[Need]) -> tuple[str, str]:
    """(sentence, tone) for the top of the Overview: the answer to 'is everything all right?'."""
    if not snapshot.get("ok"):
        return (NO_ANSWER, "warn") if snapshot.get("trouble") else ("Meowth is not running", "bad")
    state = snapshot["state"]
    urgent = [item for item in items if item.level == "bad"]
    asks = [item for item in items if item.level == "warn"]
    if urgent:
        return (urgent[0].title, "bad")
    if asks:
        return (asks[0].title if len(asks) == 1 else f"{len(asks)} things need you", "warn")
    kind = "real money" if state.get("mode") == "live" else "practice money"
    return (f"All good. Meowth is running with {kind}", "good")


def mode_pill(snapshot: dict) -> tuple[str, str]:
    """(text, tone) for the small label under the name. Words first, colour second."""
    if not snapshot.get("ok"):
        return ("No answer", "warn") if snapshot.get("trouble") else ("Not running", "off")
    state = snapshot["state"]
    if state.get("halted"):
        return ("Halted", "bad")
    if state.get("needs_attention"):
        return ("Needs you", "bad")
    if state.get("mode") == "live":
        paused = state.get("live_paused") or state.get("stopped")
        return ("Live, paused", "warn") if paused else ("Live, real money", "live")
    return ("Practice, buying paused", "warn") if state.get("stopped") else ("Practice money", "practice")


# ------------------------------------------------------------------------------------------- figures


def figures(state: dict) -> list[tuple[str, str, str]]:
    """The strip of numbers under the total: (label, value, tone)."""
    gain, income = _num(state.get("unrealized_pnl_usd")), _num(state.get("lifetime_income_usd"))
    cost = _num(state.get("invested_usd")) - gain
    share = f"  ({gain / cost:+.1%})" if cost > 0.01 and abs(gain) > 0.004 else ""

    def tone(value: float) -> str:
        return "good" if value > 0.004 else "bad" if value < -0.004 else ""

    return [
        ("Cash", money(_num(state.get("cash_usd"))), ""),
        ("Invested", money(_num(state.get("invested_usd"))), ""),
        ("Gain on holdings", signed(gain) + share, tone(gain)),
        ("Income, all time", signed(income), tone(income)),
    ]


def pot_words(state: dict) -> str:
    limit = state.get("money_limit") if isinstance(state.get("money_limit"), dict) else {}
    why = str(limit.get("explanation") or "").strip()
    if limit.get("source") == "buying_power" and why:
        return f"Pot: {why}"
    return f"Pot limit {money(_num(state.get('pot_cap_usd')))}" + (f" ({why})" if why else "")


def market_words(equity: list, benchmark: list) -> tuple[str, str]:
    """How the account compares with the same deposits held in the S&P 500 fund: (sentence, tone)."""
    mine, theirs = points(equity), points(benchmark)
    if len(mine) < 2 or not theirs or mine[-1][0] != theirs[-1][0]:
        return ("", "")
    gap = mine[-1][1] - theirs[-1][1]
    if abs(gap) < 0.005:
        return ("Level with the same money in the S&P 500", "")
    return (f"{money(abs(gap))} {'ahead of' if gap > 0 else 'behind'} the same money in the S&P 500",
            "good" if gap > 0 else "bad")


def points(series: Any) -> list[tuple[date, float]]:
    """The readable (day, value) points of a series, in order; anything else is dropped, never guessed."""
    out: list[tuple[date, float]] = []
    for item in series or []:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        value = item[1]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            continue
        try:
            stamp = str(item[0])  # a full time is shown on the day it was here, not on the day it was in London
            out.append((parse_ts(stamp).astimezone().date() if len(stamp) > 10 else date.fromisoformat(stamp), float(value)))
        except (TypeError, ValueError, OverflowError, OSError):
            continue
    return sorted(out, key=lambda point: point[0])


def in_range(series: list[tuple[date, float]], name: str) -> list[tuple[date, float]]:
    days = RANGES.get(name)
    if days is None or not series:
        return series
    first = series[-1][0] - timedelta(days=days)
    return [point for point in series if point[0] >= first]


def nice_ticks(low: float, high: float, wanted: int = 4) -> list[float]:
    """Round axis values covering low..high (1, 2, 2.5 or 5 times a power of ten apart)."""
    if not (math.isfinite(low) and math.isfinite(high)):
        return []
    if high - low < 1e-9:
        pad = max(abs(high) * 0.01, 1.0)
        low, high = low - pad, high + pad
    raw = (high - low) / max(1, wanted)
    power = 10 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw - 1e-12)
    first, ticks = math.floor(low / step) * step, []
    while first <= high + step * 1.0001:
        ticks.append(round(first, 10))
        if first >= high:
            break
        first += step
    return ticks


# ------------------------------------------------------------------------------------------- tables: (shown, sort key) cells


Cell = tuple[str, Any]
HOLDINGS_COLUMNS = ("Symbol", "Shares", "Average cost", "Price now", "Value", "Share of account", "Gain", "Gain %")


def holdings(state: dict) -> list[tuple[Cell, ...]]:
    """One row per position, largest first. Every number carries its own sort key, so $1,000 sorts above $90."""
    prices, missing = state.get("prices") or {}, set(state.get("prices_missing") or [])
    total = _num(state.get("equity_usd"))
    rows = []
    for symbol, held in (state.get("positions") or {}).items():
        quantity, cost = _num(held.get("quantity")), _num(held.get("cost_basis_usd"))
        average = _num(held.get("avg_cost"))
        price = _num(prices.get(symbol), average)
        value = quantity * price
        gain = value - cost
        share = value / total if total > 0 else 0.0
        percent = gain / cost if cost > 0 else 0.0
        rows.append((
            (str(symbol), str(symbol)), (f"{quantity:,.4f}", quantity), (money(average), average),
            (money(price) + ("  no quote" if symbol in missing else ""), price), (money(value), value),
            (f"{share:.1%}", share), (signed(gain), gain), (f"{percent:+.1%}" if abs(percent) >= 0.0005 else "0.0%", percent),
        ))
    return sorted(rows, key=lambda row: -row[4][1])


CRISIS = 0.51  # the S&P 500 from October 2007 to February 2009, month-end closes with dividends


def falls(state: dict) -> list[tuple[str, str, str]]:
    """[(what happens, what it costs, what the account would be worth)]: plain arithmetic on what is held now."""
    rows, total = holdings(state), _num(state.get("equity_usd"))
    worth = sum(row[4][1] for row in rows)
    if not rows or worth <= 0 or total <= 0:
        return []
    top, value = rows[0][0][0], rows[0][4][1]
    cases = [("Everything held falls 10%", 0.10 * worth), ("Everything held falls 20%", 0.20 * worth),
             (f"Everything held falls {CRISIS:.0%}, like the S&P 500 in 2007 to 2009", CRISIS * worth),
             (f"Only {top}, the largest, loses half", 0.5 * value)]
    return [(what, f"{signed(-loss)}  ({-loss / total:+.1%})", money(total - loss)) for what, loss in cases]


ACTIVITY_COLUMNS = ("When", "Kind", "What happened")
KIND_WORDS = {
    "order": "Order", "fill": "Filled", "approval": "Approval", "error": "Problem", "stop": "Paused", "resume": "Resumed",
    "halt": "Halt", "risk": "Limit", "dry_run": "Practice run", "rebalance": "Rebalance", "mode": "Mode", "pot": "Pot",
    "deposit": "Deposit", "withdrawal": "Withdrawal", "dividend": "Dividend",
}


def kind_word(kind: Any) -> str:
    text = str(kind or "")
    return KIND_WORDS.get(text, text.replace("_", " ").capitalize())


def activity(items: list) -> list[tuple[Cell, ...]]:
    rows = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        try:
            key = parse_ts(item.get("ts")).timestamp()
        except (TypeError, ValueError):
            key = 0.0
        text = str(item.get("message", ""))
        rows.append(((when_text(item.get("ts")), key), (kind_word(item.get("kind")), kind_word(item.get("kind"))), (text, text)))
    return rows


PLAN_COLUMNS = ("Would", "Symbol", "Amount", "Now", "Target", "Why", "Needs your yes")


def _sentence(text: Any) -> str:
    text = str(text or "")
    return text[:1].upper() + text[1:]


def plan_rows(plan: dict | None) -> list[tuple[Cell, ...]]:
    rows = []
    for order in (plan or {}).get("orders") or []:
        if not isinstance(order, dict):
            continue
        sell = order.get("side") == "sell"
        amount = _num(order.get("notional_usd"))
        shown = "all shares" if sell and _num(order.get("target_usd")) <= 0.004 else money(amount)
        asks = bool(order.get("needs_approval"))
        rows.append((
            ("Sell" if sell else "Buy", 0 if sell else 1), (str(order.get("symbol") or "?"),) * 2, (shown, amount),
            (money(_num(order.get("current_usd"))), _num(order.get("current_usd"))),
            (money(_num(order.get("target_usd"))), _num(order.get("target_usd"))),
            (_sentence(order.get("why")),) * 2, ("Yes" if asks else "No", int(asks)),
        ))
    return rows


def plan_summary(plan: dict | None) -> str:
    """One sentence on the whole plan."""
    orders = [o for o in (plan or {}).get("orders") or [] if isinstance(o, dict)]
    pot = (plan or {}).get("pot_usd")
    tail = f" The pot is {money(_num(pot))}." if pot is not None else ""
    if not orders:
        return "No orders: the holdings already match this month's targets." + tail
    sells = [o for o in orders if o.get("side") == "sell"]
    buys = [o for o in orders if o.get("side") != "sell"]
    parts = []
    for name, group in (("sell", sells), ("buy", buys)):
        if group:
            parts.append(f"{name} {money(sum(_num(o.get('notional_usd')) for o in group))} in {len(group)} "
                         f"order{'' if len(group) == 1 else 's'}")
    return f"Meowth would {' and '.join(parts)}.{tail}"


RANK_COLUMNS = ("Rank", "Symbol", "Score", "Share", "Why", "1 month", "3 months", "6 months", "12 months", "Above average")


def rank_rows(plan: dict | None) -> list[tuple[Cell, ...]]:
    """Every candidate, best first: its returns, whether it is above its average, and what the rule did with it."""
    def share(value: Any) -> Cell:
        good = isinstance(value, (int, float)) and not isinstance(value, bool) and value == value
        return (f"{value:+.1%}", float(value)) if good else ("too new", -99.0)

    rows = []
    for row in ((plan or {}).get("ranking") or {}).get("rows") or []:
        if not isinstance(row, dict):
            continue
        back, average = row.get("returns") or {}, _num(row.get("average"))
        weight = _num(row.get("weight"))
        rows.append((
            (str(row.get("rank")), _num(row.get("rank"))), (str(row.get("symbol") or "?"),) * 2, share(row.get("score")),
            (f"{weight:.1%}" if weight > 0 else "", weight), (_sentence(row.get("why")),) * 2,
            share(back.get("1")), share(back.get("3")), share(back.get("6")), share(back.get("12")),
            share(_num(row.get("last")) / average - 1 if average > 0 else None),
        ))
    return rows


def rank_words(plan: dict | None) -> str:
    """What the list means, and who is not on it."""
    told = (plan or {}).get("ranking")
    if not isinstance(told, dict):
        return "The ranking needs Meowth 2.2.0 or later to be running; the one that runs now is older." if plan else ""
    rows = [r for r in told.get("rows") or [] if isinstance(r, dict)]
    held = sum(1 for r in rows if r.get("outcome") == "held")
    text = (f"{held} of {len(rows)} candidates are picked. The score is the average of the four returns, taken from month-end "
            "prices; a pick must also be above its long average.")
    core = told.get("core") or {}
    if _num(core.get("weight")) > 0:
        text += f" On top of that, {_num(core.get('weight')):.0%} always stays in {core.get('symbol')}; the shares below are before that."
    out = [str(s) for s in [*(told.get("unranked") or []), *(told.get("missing") or [])]]
    if out:
        more = f" and {len(out) - 12} more" if len(out) > 12 else ""
        text += f" Not ranked, because their price history is missing or too short: {', '.join(sorted(out)[:12])}{more}."
    return text


def as_csv(columns: tuple[str, ...], rows: list[tuple[Cell, ...]], raw_numbers: bool = True) -> str:
    """The table for a spreadsheet: plain numbers, and no cell that a spreadsheet would run as a formula.

    A cell whose text holds no figure ("", "too new", "not known") is written as shown: its number only sorts it.
    """
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(columns)
    for row in rows:
        cells = []
        for name, (shown, key) in zip(columns, row):
            value: Any = key if raw_numbers and isinstance(key, float) and any(c.isdigit() for c in shown) else shown
            if name == "When" and value is key:
                value = f"{datetime.fromtimestamp(key):%Y-%m-%d %H:%M:%S}"  # local time, sorted by a spreadsheet as a date
            if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
                value = "'" + value
            cells.append(value)
        writer.writerow(cells)
    return out.getvalue()


# ------------------------------------------------------------------------------------------- approvals and what is next


@dataclass(frozen=True)
class Waiting:
    id: str
    title: str
    detail: str
    real_money: bool
    sell: bool
    expires: str


def _position_words(order: dict) -> str:
    """Where this order starts and where it leads, when Meowth said so (2.3.0 and later)."""
    have, want = order.get("current_usd"), order.get("target_usd")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in (have, want)):
        return ""
    if have <= 0.004:
        return f"You hold none yet; this month's target is {money(want)}. "
    if want <= 0.004:
        return f"You hold {money(have)}; this month's target is none, so all of it would go. "
    return f"You hold {money(have)}; this month's target is {money(want)}. "


def approvals(state: dict, now: datetime | None = None) -> list[Waiting]:
    now = now or datetime.now(timezone.utc)
    out = []
    for item in state.get("pending_approvals") or []:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        order = item.get("order") if isinstance(item.get("order"), dict) else {}
        title, _old = approval_text(item)
        side, _space, rest = title.partition(" ")
        try:
            left = (parse_ts(item.get("expires_at")) - now).total_seconds()
            expires = f"Expires in {span_words(left)}" if left > 0 else "Expired"
        except (TypeError, ValueError):
            expires = ""
        why = str(order.get("why") or "rebalance")
        sums = _position_words(order)
        out.append(Waiting(str(item["id"]), f"{side.capitalize()} {rest}",
                           f"{why[:1].upper()}{why[1:200]}. {sums}Asked {when_text(item.get('created_at'))}.",
                           order.get("mode") == "live", side == "SELL", expires))
    return out


def upcoming(state: dict, expiry: datetime | None, now: datetime | None = None) -> list[tuple[str, str]]:
    """The 'What is next' list: (label, value)."""
    now = now or datetime.now(timezone.utc)
    window = state.get("approval_window") if isinstance(state.get("approval_window"), dict) else {}
    if window.get("open_now"):
        market = "open now"
    else:
        market = when_text(window.get("next_open"), now) or "not known"
    out = [("Trading window", market)]
    if state.get("mode") == "live":
        out.append(("Robinhood sign-in", sign_in_words(expiry, now)))
    out.append(("Orders in progress", str(len(state.get("open_orders") or [])) if state.get("open_orders") else "none"))
    return out


def open_orders(state: dict) -> list[tuple[str, str]]:
    out = []
    for order in state.get("open_orders") or []:
        if isinstance(order, dict):
            amount = order.get("notional_usd")
            size = money(_num(amount)) if amount is not None else f"{_num(order.get('quantity')):,.4f} shares"
            out.append((f"{str(order.get('side') or '?').capitalize()} {size} of {order.get('symbol') or '?'}",
                        str(order.get("waiting_for") or order.get("state") or "")))
    return out


def hands_free(state: dict) -> tuple[str, float]:
    return hands_free_text(state)


# ------------------------------------------------------------------------------------------- reports


def period(name: str, today: date) -> tuple[date, date]:
    """The dates of a named period, both included."""
    first = today.replace(day=1)
    if name == "Last month":
        end = first - timedelta(days=1)
        return end.replace(day=1), end
    if name == "This year":
        return today.replace(month=1, day=1), today
    if name == "Last 7 days":
        return today - timedelta(days=6), today
    return first, today


PERIODS = ("This month", "Last month", "Last 7 days", "This year", "Pick dates")


def utc_bounds(start: date, end: date) -> tuple[str, str]:
    """Local days as the UTC timestamps the books use, so an evening trade counts on the day the owner saw it."""
    def utc(day: date) -> datetime:
        return datetime(day.year, day.month, day.day).astimezone().astimezone(timezone.utc)

    last = utc(end + timedelta(days=1)) - timedelta(microseconds=1)
    return utc(start).isoformat(timespec="seconds"), last.isoformat(timespec="microseconds")


def report_rows(summary: dict) -> list[tuple[str, str, str]]:
    """(label, value, tone) for the money of one period."""
    def tone(value: float) -> str:
        return "good" if value > 0.004 else "bad" if value < -0.004 else ""

    realized, dividends = _num(summary.get("realized_pnl_usd")), _num(summary.get("dividends_usd"))
    return [
        ("Income", signed(realized + dividends), tone(realized + dividends)),
        ("from sales", signed(realized), tone(realized)),
        ("from dividends", signed(dividends), tone(dividends)),
        ("Bought", money(_num(summary.get("buys_usd"))), ""),
        ("Sold", money(_num(summary.get("sells_usd"))), ""),
        ("Orders filled", str(int(_num(summary.get("fills")))), ""),
        ("Fees paid", money(_num(summary.get("fees_usd"))), ""),
        ("Deposits", money(_num(summary.get("deposits_usd"))), ""),
        ("Withdrawals", money(_num(summary.get("withdrawals_usd"))), ""),
    ]
