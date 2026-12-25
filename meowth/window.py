"""Meowth's window: a native desktop view of the running Meowth (black, neon orange, cyan).

The window is a client of the local dashboard API (dashboard.py): it reads the port and this
session's access key from the home folder's data files and asks 127.0.0.1 only. It holds no trading
logic and no settings. Everything it can change goes through the same endpoints as the web page:
approve / deny a waiting order, pause buying, allow buying again. Closing it changes nothing.

Layout of this file: logic first (no tkinter: Api, gather, the text helpers), the widgets last.
The network runs on a worker thread; tkinter is touched from its own thread only, through a queue.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import subprocess
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import __version__, newsdesk
from .util import money, parse_ts, read_json, read_text_with_retry

log = logging.getLogger(__name__)

PALETTE = {
    "bg": "#000000", "surface": "#0d0d0d", "surface2": "#161616", "border": "#262626", "divider": "#1a1a1a",
    "text": "#f5f5f5", "muted": "#9a9a9a", "faint": "#5c5c5c",
    "accent": "#ff7a00", "accent_dark": "#cc6200", "on_accent": "#000000",  # neon orange
    "cyan": "#00e5ff", "good": "#00e5ff", "bad": "#ff3d3d", "warn": "#ffb020",
}
# header pill per state: (text, fill, text colour)
PILLS = {
    "live": ("●  LIVE", "#2b1500", PALETTE["accent"]),
    "live_paused": ("‖  LIVE, PAUSED", "#2b2208", PALETTE["warn"]),
    "practice": ("●  PRACTICE", "#00262b", PALETTE["cyan"]),
    "stopped": ("‖  BUYING PAUSED", "#2b2208", PALETTE["warn"]),
    "attention": ("!  NEEDS YOU", "#2b0a0a", PALETTE["bad"]),
    "halted": ("■  HALTED", "#3a0505", PALETTE["bad"]),  # 1.4.0: nothing is sent to the broker
    "off": ("○  NOT RUNNING", "#1a1a1a", PALETTE["muted"]),
}
PAGES = ("Overview", "Holdings", "Approvals", "Activity", "News", "Money", "Fleet chat")  # 1.10.0: News
REFRESH_SECONDS = 2.0
REFRESH_MINIMISED_SECONDS = 10.0
SERIES_EVERY_SECONDS = 60.0  # the chart's points change once a day: asked for once a minute
ACTIVITY_ROWS = 80
TIMEOUT_SECONDS = 4.0
NOT_RUNNING = "Meowth is not running. Press Start Meowth, or double-click start_meowth.bat."
SLOW = f"Meowth did not answer within {TIMEOUT_SECONDS:.0f} seconds."

Transport = Callable[[str, str, dict, bytes], tuple[int, bytes]]


class ApiError(Exception):
    """A request the dashboard did not answer with 200; `status` is 0 when no answer came.

    `running` (2.5.0): Meowth is there all the same: it answered with an error, or took too long to answer.
    """

    def __init__(self, message: str, status: int = 0, running: bool | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.running = status != 0 if running is None else running


def _http(method: str, url: str, headers: dict, body: bytes) -> tuple[int, bytes]:
    """One request to the local dashboard. No proxy is ever used for 127.0.0.1."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url, data=body if method == "POST" else None, headers=headers, method=method)
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as answer:
            return answer.status, answer.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


class Api:
    """The dashboard API of the Meowth running for one home folder."""

    def __init__(self, home: Path, transport: Transport | None = None) -> None:
        self.home = Path(home)
        self._transport = transport or _http

    def address(self) -> tuple[int, str] | None:
        """(port, access key) of the running Meowth; None when its data files are not there.

        Read again for every request: both change each time Meowth starts.
        """
        info = read_json(self.home / "data" / "dashboard.json")
        try:
            token = read_text_with_retry(self.home / "data" / "dashboard.token").strip()
        except OSError:
            return None
        port = info.get("port") if isinstance(info, dict) else None
        if isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536 or not token:
            return None
        return port, token

    def call(self, method: str, path: str, payload: Any = None) -> Any:
        found = self.address()
        if found is None:
            raise ApiError(NOT_RUNNING)
        port, token = found
        headers = {"Authorization": f"Bearer {token}", "Host": f"127.0.0.1:{port}"}
        body = b""
        if method == "POST":
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload if payload is not None else {}).encode("utf-8")
        try:
            status, raw = self._transport(method, f"http://127.0.0.1:{port}{path}", headers, body)
        except (OSError, ValueError) as exc:  # refused, timed out, reset: Meowth is not answering
            if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
                raise ApiError(SLOW, running=True) from exc  # something holds the port open: busy, not gone
            raise ApiError(NOT_RUNNING) from exc
        try:
            answer = json.loads(raw.decode("utf-8")) if raw else None
        except (UnicodeDecodeError, ValueError):
            answer = None
        if status != 200:
            reason = answer.get("error") if isinstance(answer, dict) else None
            raise ApiError(str(reason or f"the dashboard answered {status}"), status)
        return answer

    def get(self, path: str) -> Any:
        return self.call("GET", path)

    def post(self, path: str, payload: Any = None) -> Any:
        return self.call("POST", path, payload)

    def web_link(self) -> str | None:
        found = self.address()
        return None if found is None else f"http://127.0.0.1:{found[0]}/#token={found[1]}"


def fleet_budget_view(folder: Path | None = None) -> dict | None:
    """Today's shared chat budget, read only; None when no agent has written one yet."""
    from .fleet_budget import FleetBudget, budget_folder

    where = Path(folder) if folder is not None else budget_folder()
    if not (where / "chat_budget.json").is_file():
        return None
    try:
        return FleetBudget("Meowth", where).snapshot()
    except Exception as exc:  # a status tile must never take the window down
        log.warning("Fleet budget could not be read: %s", exc)
        return None


def gather(api: Api, want_series: bool = True, budget_folder: Path | None = None,
           activity_rows_wanted: int = ACTIVITY_ROWS) -> dict:
    """Everything one refresh shows. Never raises: {"ok": False, "reason": ...} when Meowth is silent."""
    out: dict[str, Any] = {"ok": False, "reason": "", "at": time.time(), "budget": fleet_budget_view(budget_folder),
                           "allocation": allocation_view(budget_folder), "news": news_view(api.home)}
    try:
        out["state"] = api.get("/api/state")
        out["activity"] = api.get(f"/api/activity?limit={int(activity_rows_wanted)}")
        if want_series:
            out["equity"] = api.get("/api/series?metric=equity").get("points", [])
            out["benchmark"] = api.get("/api/series?metric=benchmark").get("points", [])
    except ApiError as exc:
        out["reason"], out["trouble"] = str(exc), exc.running
        return out
    except (AttributeError, TypeError) as exc:  # an answer of an unexpected shape
        out["reason"] = f"The dashboard's answer could not be read ({exc})."
        return out
    if not isinstance(out["state"], dict) or not isinstance(out["activity"], list):
        out["reason"] = "The dashboard's answer could not be read."
        return out
    out["ok"] = True
    return out


# --------------------------------------------------------------------------- 1.10.0: News (no tkinter)


def news_view(home: Path) -> dict:
    """What the News page shows, read from files only (the running Meowth's news thread writes
    data/news/news.json; the Event guard is the owner's file). Works while Meowth is stopped. Never raises."""
    try:
        state = newsdesk.read_state(str(home)) or {}
    except Exception:  # noqa: BLE001 - a news file must never break the window
        state = {}
    try:
        guard = newsdesk.read_event_guard(str(home), "Meowth")
    except Exception:  # noqa: BLE001
        guard = dict(newsdesk.GUARD_DEFAULTS["Meowth"])
    try:
        upcoming = newsdesk.upcoming_events(days=60)
    except Exception:  # noqa: BLE001
        upcoming = []
    return {"state": state if isinstance(state, dict) else {}, "guard": guard, "upcoming": upcoming}


def news_lines(view: dict | None, limit: int = 40) -> list[tuple[str, str, str, str]]:
    """(level, headline, meta line, link) per item, most important first, as the page lists them."""
    out = []
    for it in ((view or {}).get("state") or {}).get("top") or []:
        if not isinstance(it, dict) or not it.get("title"):
            continue
        held = ", ".join((it.get("holdings") or [])[:3])
        meta = "  ·  ".join(p for p in (str(it.get("source") or ""), newsdesk.local_when(it["published"])
                                         if it.get("published") else "", f"you hold {held}" if held else "",
                                         str(it.get("why") or "")) if p)
        if it.get("meaning"):
            meta += f"\nWhat it may mean: {it['meaning']}"
        out.append((str(it.get("level") or "low"), str(it["title"]), meta, str(it.get("link") or "")))
        if len(out) >= limit:
            break
    return out


def news_side_text(view: dict | None) -> dict[str, str]:
    """The right-hand cards: suggestion, coming up, guard, sources."""
    view = view or {}
    st, guard = view.get("state") or {}, view.get("guard") or {}
    when = st.get("last_checked")
    try:
        checked = datetime.fromisoformat(str(when)).astimezone().strftime("%a %b %d, %I:%M %p").replace(", 0", ", ") if when else "never"
    except ValueError:
        checked = "never"
    sources = f"Last checked: {checked}."
    if st.get("feeds"):
        sources += f"\n{st.get('feeds_ok', 0)} of {st.get('feeds_total', 0)} sources answered."
        bad = [str(f.get("name") or f.get("id") or "?") for f in st["feeds"] if isinstance(f, dict) and not f.get("ok")]
        if bad:
            sources += "\nNot answering: " + ", ".join(bad)
    elif not when:
        sources += "\nThe news check runs every 30 minutes while Meowth is running."
    ups = [f"{e['title']}: {newsdesk.local_when(e['at'])}" for e in (view.get("upcoming") or [])[:6]]
    return {
        "suggestion": str(st.get("suggestion") or "No news read yet. Nothing here changes how Meowth trades."),
        "upcoming": "\n".join(ups) or "No Fed, CPI or jobs dates in the next 60 days.",
        "guard": newsdesk.guard_words("Meowth", guard),
        "guard_button": "Switch the Event guard off" if guard.get("enabled") else "Switch the Event guard on...",
        "sources": sources,
    }


GUARD_RESEARCH = ("Tested on 12 years of Meowth's own monthly rule (strategy_research_2026-12-07_event_guard): only 7 "
                  "of 144 rebalances fell on a Fed day and waiting a day made no reliable difference (-0.5% to +2.4%, "
                  "within noise). Recommendation: leave it OFF.")


def set_guard(home: Path, on: bool, typed: str = "") -> str:
    """The owner's switch (the News page). ON needs the typed word GUARD. Returns the words to show."""
    newsdesk.set_event_guard(str(home), "Meowth", on, typed)
    return newsdesk.guard_words("Meowth", newsdesk.read_event_guard(str(home), "Meowth"))


# --------------------------------------------------------------------------- text helpers (no tkinter)


def _num(value: Any, default: float = 0.0) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def signed(value: float) -> str:
    """+$1.20 / -$3.00 / $0.00."""
    return ("+" if value > 0.004 else "") + money(value if abs(value) > 0.004 else 0.0)


def pill_state(snapshot: dict) -> str:
    """Which header pill to show."""
    if not snapshot.get("ok"):
        return "off"
    state = snapshot["state"]
    if state.get("halted"):
        return "halted"
    if state.get("needs_attention"):
        return "attention"
    if state.get("mode") == "live":
        return "live_paused" if state.get("live_paused") or state.get("stopped") else "live"
    return "stopped" if state.get("stopped") else "practice"


def tiles(state: dict) -> list[tuple[str, str, str]]:
    """The overview's number tiles: (label, value, tone) with tone one of '', 'good', 'bad'."""
    gain = _num(state.get("unrealized_pnl_usd"))
    income = _num(state.get("lifetime_income_usd"))
    waiting = len(state.get("pending_approvals") or [])
    return [
        ("Cash", money(_num(state.get("cash_usd"))), ""),
        ("Invested", money(_num(state.get("invested_usd"))), ""),
        ("Gain on holdings", signed(gain), "good" if gain > 0.004 else "bad" if gain < -0.004 else ""),
        ("Income, all time", signed(income), "good" if income > 0.004 else "bad" if income < -0.004 else ""),
        ("Waiting for your yes", str(waiting), "bad" if waiting else ""),
    ]


def holdings_rows(state: dict) -> list[tuple[str, str, str, str, str, str]]:
    """(fund, shares, average cost, price, value, gain) per position, largest first."""
    prices = state.get("prices") or {}
    missing = set(state.get("prices_missing") or [])
    rows = []
    for symbol, held in (state.get("positions") or {}).items():
        quantity, cost = _num(held.get("quantity")), _num(held.get("cost_basis_usd"))
        price = _num(prices.get(symbol), _num(held.get("avg_cost")))
        value = quantity * price
        rows.append((value, (
            symbol, f"{quantity:,.4f}", money(_num(held.get("avg_cost"))),
            money(price) + (" (no quote)" if symbol in missing else ""), money(value), signed(value - cost),
        )))
    return [row for _value, row in sorted(rows, key=lambda item: -item[0])]


def hands_free_text(state: dict) -> tuple[str, float]:
    """One sentence on what may go out without asking, and the used share of the month (0..1)."""
    block = state.get("hands_free")
    if not isinstance(block, dict):
        return "Every order waits for your yes.", 0.0
    if state.get("mode") == "live" and state.get("supervised_live") and not state.get("live_proof"):
        return ("Hands-free starts after the first real order has been checked. Until then every real order "
                "waits for your yes, one at a time."), 0.0
    ask_above = _num(block.get("ask_above_usd"))
    cap = block.get("month_cap_usd")
    used = _num(block.get("used_usd"))
    if ask_above <= 0 or (cap is not None and _num(cap) <= 0):
        return "Hands-free is off: every order waits for your yes.", 0.0
    if cap is None:
        return f"Orders under {money(ask_above)} go out on their own. {money(used)} this month, no monthly ceiling.", 0.0
    share = min(1.0, used / _num(cap)) if _num(cap) > 0 else 1.0
    return (f"Orders under {money(ask_above)} go out on their own: {money(used)} of {money(_num(cap))} "
            f"used this month. Past that, Meowth asks."), share


def budget_text(view: dict | None) -> tuple[str, float, list[tuple[str, str]]]:
    """(headline, spent share 0..1, [(agent, amount)]) for the shared chat budget."""
    if view is None:
        return "No chat has been paid for today.", 0.0, []
    if view.get("unreadable") or view.get("damaged"):
        return "The budget file cannot be read: the bots stay quiet until tomorrow.", 1.0, []
    cap, spent = _num(view.get("cap_usd")), _num(view.get("spent_usd"))
    people = []
    for agent, entry in sorted((view.get("by_agent") or {}).items()):
        amount = _num(entry.get("usd")) if isinstance(entry, dict) else _num(entry)
        people.append((str(agent), f"${amount:,.4f}"))
    share = min(1.0, spent / cap) if cap > 0 else 1.0
    return f"${spent:,.2f} of ${cap:,.2f} spent on chat today, all bots together.", share, people


def when_text(stamp: Any, now: datetime | None = None) -> str:
    """An ISO time as local 'Thu 19 Nov 19:41' ('19:41' for today); '' when it cannot be read."""
    try:
        local = parse_ts(stamp).astimezone()
    except (TypeError, ValueError):
        return ""
    today = (now or datetime.now(timezone.utc)).astimezone().date()
    return local.strftime("%H:%M") if local.date() == today else local.strftime("%a %d %b %H:%M")


def activity_rows(items: list) -> list[tuple[str, str, str]]:
    """(when, kind, what happened) per activity entry, newest first as given."""
    rows = []
    for item in items:
        if isinstance(item, dict):
            rows.append((when_text(item.get("ts")), str(item.get("kind", ""))[:14], str(item.get("message", ""))[:300]))
    return rows


def approval_text(item: dict) -> tuple[str, str]:
    """(headline, details) for one waiting order."""
    order = item.get("order") if isinstance(item.get("order"), dict) else {}
    side = str(order.get("side", "?")).upper()[:8]
    amount = order.get("notional_usd")
    amount_text = money(_num(amount)) if isinstance(amount, (int, float)) and not isinstance(amount, bool) else "?"
    live = order.get("mode") == "live"
    headline = f"{side} about {amount_text} of {str(order.get('symbol', '?'))[:12]}"
    details = (f"{'REAL money' if live else 'Practice money'}  ·  why: {str(order.get('why', 'rebalance'))[:60]}"
               f"  ·  asked {when_text(item.get('created_at'))}  ·  expires {when_text(item.get('expires_at'))}")
    return headline, details


def chart_lines(equity: list, benchmark: list, width: int, height: int, pad: int = 8) -> dict:
    """Canvas coordinates for the two lines, on one shared scale. Empty lists when under two points."""
    def values(points: list) -> list[float]:
        return [_num(p[1]) for p in points if isinstance(p, (list, tuple)) and len(p) >= 2]

    mine, theirs = values(equity), values(benchmark)
    if len(mine) < 2 or width <= 2 * pad or height <= 2 * pad:
        return {"equity": [], "benchmark": [], "low": 0.0, "high": 0.0}
    everything = mine + (theirs if len(theirs) >= 2 else [])
    low, high = min(everything), max(everything)
    span = high - low

    def line(series: list[float]) -> list[float]:
        if len(series) < 2:
            return []
        step = (width - 2 * pad) / (len(series) - 1)
        flat: list[float] = []
        for index, value in enumerate(series):
            share = (value - low) / span if span > 0 else 0.5  # nothing has moved yet: a line through the middle
            flat += [round(pad + index * step, 1), round(height - pad - share * (height - 2 * pad), 1)]
        return flat

    return {"equity": line(mine), "benchmark": line(theirs), "low": low, "high": high}



# --------------------------------------------------------------------------- 1.5.0: the Money page (no tkinter)

# Where the ceiling slider stops; one position past the last one means "no ceiling".
CEILING_STEPS = (100, 200, 300, 500, 750, 1000, 1500, 2000, 3000, 5000, 7500, 10000, 15000, 25000, 50000, 100000)
NO_CEILING = len(CEILING_STEPS)
MIX_STEP = 5


def ceiling_from_slider(position: int) -> float | None:
    """Dollars for a slider position; None at the far right ("no ceiling")."""
    position = int(position)
    return None if position >= NO_CEILING else float(CEILING_STEPS[max(0, position)])


def slider_from_ceiling(ceiling: float | None) -> int:
    """The slider position showing a ceiling: the first stop at or above it; far right for None."""
    if ceiling is None:
        return NO_CEILING
    for position, stop in enumerate(CEILING_STEPS):
        if stop >= ceiling:
            return position
    return NO_CEILING - 1


def parse_ceiling_box(text: str) -> float | None:
    """The exact-number box: '' or 'none' = no ceiling; else dollars of zero or more. ValueError otherwise."""
    cleaned = str(text).strip().lower().replace("$", "").replace(",", "")
    if cleaned in ("", "none", "no ceiling", "no"):
        return None
    try:
        value = float(cleaned)
    except ValueError as exc:
        raise ValueError(f"'{text}' is not a dollar amount") from exc
    if value != value or value in (float("inf"), float("-inf")) or value < 0:
        raise ValueError(f"'{text}' is not a dollar amount of zero or more")
    return round(value, 2)


def ceiling_words(ceiling: float | None) -> str:
    return "no ceiling" if ceiling is None else f"at most {money(ceiling)}"


OWN_ACCOUNT, SHARED_POOL = "own_account", "shared_pool"
BASIS_WORDS = {OWN_ACCOUNT: "Each bot uses all of its own account", SHARED_POOL: "Split one pool by a mix"}


def money_summary(mix_percent: int, meowth_ceiling: float | None, zapp_ceiling: float | None,
                  basis: str = OWN_ACCOUNT) -> str:
    """What Save will store, in plain words (the are-you-sure text)."""
    mix = min(100, max(0, int(mix_percent)))
    if basis != SHARED_POOL:  # 1.5.1: the default. The accounts are separate, so each bot gets all of its own.
        return (
            f"Meowth may use ALL the money in its own account ({ceiling_words(meowth_ceiling)}).\n"
            f"Zapp may use ALL the money in its own account ({ceiling_words(zapp_ceiling)}).\n\n"
            "No mix is applied. This counts only when a bot's own setting says to use buying power. "
            "All other limits stay. Save this?"
        )
    return (
        f"Meowth may use {mix}% of the money in your accounts ({ceiling_words(meowth_ceiling)}).\n"
        f"Zapp may use {100 - mix}% ({ceiling_words(zapp_ceiling)}).\n\n"
        "Each bot can only ever spend what is in its OWN account, and only when its own setting says "
        "to use buying power. All other limits stay. Save this?"
    )


def save_allocation(mix_percent: int, meowth_ceiling: float | None, zapp_ceiling: float | None,
                    folder: Path | None = None, basis: str = OWN_ACCOUNT) -> dict:
    """Store the owner's basis, mix and ceilings (the one file this window ever writes)."""
    from . import fleet_allocation

    mix = min(100, max(0, int(mix_percent)))
    return fleet_allocation.write_settings(
        {"Meowth": mix / 100.0, "Zapp": (100 - mix) / 100.0}, {"Meowth": meowth_ceiling, "Zapp": zapp_ceiling}, folder,
        basis=basis)


def allocation_view(folder: Path | None = None) -> dict | None:
    """The shares, ceilings and each bot's last live report; None when it cannot be read."""
    from . import fleet_allocation

    try:
        return fleet_allocation.view(folder)
    except Exception as exc:  # a status page must never take the window down
        log.warning("Allocation could not be read: %s", exc)
        return None


def age_words(seconds: float | None) -> str:
    if seconds is None:
        return "never"
    if seconds < 90:
        return "just now"
    if seconds < 5400:
        return f"{int(seconds // 60)} min ago"
    if seconds < 172800:
        return f"{int(seconds // 3600)} h ago"
    return f"{int(seconds // 86400)} days ago"


def money_rows(view: dict | None) -> list[tuple[str, str, str, str, str, str]]:
    """(bot, share, ceiling, money in its account, limit now, last report) per trading bot."""
    rows = []
    split = (view or {}).get("basis") == SHARED_POOL
    for agent, row in ((view or {}).get("agents") or {}).items():
        capital, limit = row.get("capital_usd"), row.get("limit_usd")
        rows.append((
            agent, f"{_num(row.get('share')):.0%}" if split else "all", ceiling_words(row.get("ceiling_usd")),
            money(_num(capital)) if capital is not None else "no live report",
            (money(_num(limit)) if limit is not None else "fixed limit") + ("" if row.get("fresh") or capital is None else " (old report)"),
            age_words(row.get("age_seconds")),
        ))
    return rows


# --------------------------------------------------------------------------- the window


def start_meowth(home: Path) -> bool:
    """Start Meowth in its own console window (start_meowth.bat of the home folder)."""
    return start_script(Path(home) / "start_meowth.bat", home)


def start_script(script: Path, home: Path) -> bool:
    """Run one of the home folder's own .bat files in a console window of its own."""
    if not Path(script).is_file():
        return False
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    subprocess.Popen(["cmd.exe", "/c", str(script)], cwd=str(home), creationflags=flags, close_fds=True)  # noqa: S603
    return True


class Window:
    """The Tk window. `root` and `api` can be handed in (tests do); `poll=False` leaves the thread off."""

    def __init__(self, home: Path, root: Any = None, api: Api | None = None, poll: bool = True,
                 fleet_folder: Path | None = None) -> None:
        import tkinter as tk
        from tkinter import ttk

        self.tk, self.ttk = tk, ttk
        self.home = Path(home)
        self.api = api or Api(self.home)
        self.root = root or tk.Tk()
        self.inbox: queue.Queue = queue.Queue()
        self.closing = threading.Event()
        self.wake = threading.Event()
        self.interval = REFRESH_SECONDS
        self.snapshot: dict = {"ok": False, "reason": "Connecting..."}
        self._series: tuple[list, list] = ([], [])
        self._shown: dict[str, Any] = {}  # what each part last drew: a part is redrawn only when it changes
        self._approval_cards: dict[str, Any] = {}
        self.fleet_folder = Path(fleet_folder) if fleet_folder is not None else None  # None = the fleet's own folder
        self._money_loaded = False  # the sliders are set from the saved file once, then they are the owner's
        self._build()
        self.show("Overview")
        if poll:
            threading.Thread(target=self._poll, name="meowth-window-poll", daemon=True).start()
            self.root.after(150, self._pump)

    # ------------------------------------------------------------------ construction

    def _build(self) -> None:
        tk, ttk, c = self.tk, self.ttk, PALETTE
        root = self.root
        root.title(f"Meowth {__version__}")
        root.geometry("1120x720")
        root.minsize(900, 600)
        root.configure(bg=c["bg"])
        root.protocol("WM_DELETE_WINDOW", self.close)
        try:  # a plain orange tile on black as the window's icon (no picture files to ship)
            self._icon = tk.PhotoImage(master=root, width=32, height=32)
            self._icon.put(c["bg"], to=(0, 0, 32, 32))
            self._icon.put(c["accent"], to=(5, 5, 27, 27))
            self._icon.put(c["bg"], to=(11, 11, 21, 21))
            root.iconphoto(False, self._icon)
        except Exception:  # an icon is decoration only
            log.debug("Window icon not set", exc_info=True)
        self.fonts = {
            "brand": ("Segoe UI", 15, "bold"), "nav": ("Segoe UI", 10, "bold"), "hero": ("Segoe UI", 34, "bold"),
            "tile": ("Segoe UI", 15, "bold"), "label": ("Segoe UI", 9), "body": ("Segoe UI", 10),
            "bold": ("Segoe UI", 10, "bold"), "mono": ("Consolas", 10),
        }
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Treeview", background=c["surface"], fieldbackground=c["surface"], foreground=c["text"],
                        bordercolor=c["border"], lightcolor=c["border"], darkcolor=c["border"], borderwidth=0,
                        rowheight=26, font=self.fonts["body"])
        style.configure("Treeview.Heading", background=c["surface2"], foreground=c["muted"], relief="flat",
                        font=self.fonts["label"])
        style.map("Treeview", background=[("selected", c["surface2"])], foreground=[("selected", c["accent"])])
        style.map("Treeview.Heading", background=[("active", c["surface2"])])
        style.configure("Vertical.TScrollbar", background=c["surface2"], troughcolor=c["bg"], bordercolor=c["bg"],
                        lightcolor=c["surface2"], darkcolor=c["surface2"], arrowcolor=c["muted"], gripcount=0,
                        relief="flat")
        style.map("Vertical.TScrollbar", background=[("active", c["border"]), ("disabled", c["bg"])],
                  arrowcolor=[("disabled", c["bg"])])
        style.configure("Treeview.Heading", bordercolor=c["surface2"], lightcolor=c["surface2"], darkcolor=c["surface2"])
        style.configure("Orange.Horizontal.TProgressbar", background=c["accent"], troughcolor=c["surface2"],
                        bordercolor=c["surface2"], lightcolor=c["accent"], darkcolor=c["accent"])
        style.configure("Cyan.Horizontal.TProgressbar", background=c["cyan"], troughcolor=c["surface2"],
                        bordercolor=c["surface2"], lightcolor=c["cyan"], darkcolor=c["cyan"])

        bar = tk.Frame(root, bg=c["bg"])
        bar.pack(fill="x", padx=18, pady=(12, 0))
        tk.Label(bar, text="MEOWTH", bg=c["bg"], fg=c["accent"], font=self.fonts["brand"]).pack(side="left")
        self.nav: dict[str, Any] = {}
        for name in PAGES:
            button = tk.Label(bar, text=name, bg=c["bg"], fg=c["muted"], font=self.fonts["nav"], padx=12, pady=6,
                              cursor="hand2")
            button.pack(side="left", padx=(14 if name == PAGES[0] else 0, 0))
            button.bind("<Button-1>", lambda _event, page=name: self.show(page))
            self.nav[name] = button
        self.pill = tk.Label(bar, text="", bg=c["surface2"], fg=c["muted"], font=self.fonts["bold"], padx=12, pady=4)
        self.pill.pack(side="right")
        tk.Frame(root, bg=c["divider"], height=1).pack(fill="x", pady=(10, 0))

        self.banner = tk.Label(root, text="", bg="#2b0a0a", fg="#ff8a8a", font=self.fonts["body"], anchor="w",
                               padx=18, pady=7, justify="left", wraplength=1040)
        self.footer = tk.Label(root, text="", bg=c["bg"], fg=c["faint"], font=self.fonts["label"], anchor="w", padx=18)
        self.footer.pack(side="bottom", fill="x", pady=(0, 8))
        self.body = tk.Frame(root, bg=c["bg"])
        self.body.pack(fill="both", expand=True, padx=18, pady=12)
        self.body.grid_rowconfigure(0, weight=1)
        self.body.grid_columnconfigure(0, weight=1)
        self.pages: dict[str, Any] = {}
        for name, build in (("Overview", self._build_overview), ("Holdings", self._build_holdings),
                            ("Approvals", self._build_approvals), ("Activity", self._build_activity),
                            ("News", self._build_news), ("Money", self._build_money), ("Fleet chat", self._build_fleet)):
            frame = tk.Frame(self.body, bg=c["bg"])
            frame.grid(row=0, column=0, sticky="nsew")
            build(frame)
            self.pages[name] = frame
        root.bind("<Unmap>", self._visibility)
        root.bind("<Map>", self._visibility)

    def _button(self, parent: Any, text: str, command: Callable[[], None], primary: bool = False) -> Any:
        c = PALETTE
        back, fore = (c["accent"], c["on_accent"]) if primary else (c["surface2"], c["text"])
        return self.tk.Button(parent, text=text, command=command, bg=back, fg=fore, activebackground=c["accent_dark"],
                              activeforeground=c["on_accent"], disabledforeground=c["faint"], relief="flat", bd=0,
                              padx=16, pady=7, font=self.fonts["bold"], cursor="hand2")

    def _card(self, parent: Any, **pack: Any) -> Any:
        frame = self.tk.Frame(parent, bg=PALETTE["surface"], highlightbackground=PALETTE["border"], highlightthickness=1)
        frame.pack(**pack)
        return frame

    def _table(self, parent: Any, columns: list[tuple[str, int, str]]) -> Any:
        holder = self.tk.Frame(parent, bg=PALETTE["bg"])
        holder.pack(fill="both", expand=True)
        table = self.ttk.Treeview(holder, columns=[name for name, _w, _a in columns], show="headings", selectmode="browse")
        for name, width, anchor in columns:
            table.heading(name, text=name, anchor=anchor)
            table.column(name, width=width, anchor=anchor, stretch=name == columns[-1][0])
        scroll = self.ttk.Scrollbar(holder, orient="vertical", command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        table.pack(side="left", fill="both", expand=True)
        return table

    def _build_overview(self, page: Any) -> None:
        tk, c = self.tk, PALETTE
        top = tk.Frame(page, bg=c["bg"])
        top.pack(fill="x")
        left = tk.Frame(top, bg=c["bg"])
        left.pack(side="left")
        tk.Label(left, text="Total value", bg=c["bg"], fg=c["muted"], font=self.fonts["label"]).pack(anchor="w")
        self.hero = tk.Label(left, text="—", bg=c["bg"], fg=c["text"], font=self.fonts["hero"])
        self.hero.pack(anchor="w")
        self.hero_note = tk.Label(left, text="", bg=c["bg"], fg=c["muted"], font=self.fonts["body"])
        self.hero_note.pack(anchor="w")
        actions = tk.Frame(top, bg=c["bg"])
        actions.pack(side="right", anchor="n")
        self.start_button = self._button(actions, "Start Meowth", self._start, primary=True)
        self.pause_button = self._button(actions, "Pause buying", self._toggle_buying)
        self.pause_button.pack(side="left", padx=(0, 8))
        self.halt_button = tk.Button(
            actions, text="Halt everything", command=self._toggle_halt, bg="#5a0a0a", fg="#ffffff",
            activebackground=c["bad"], activeforeground="#ffffff", disabledforeground=c["faint"], relief="flat", bd=0,
            padx=16, pady=7, font=self.fonts["bold"], cursor="hand2",
        )
        self.halt_button.pack(side="left", padx=(0, 8))
        self._button(actions, "Web dashboard", self._open_web).pack(side="left")

        row = tk.Frame(page, bg=c["bg"])
        row.pack(fill="x", pady=(14, 0))
        self.tile_values: list[tuple[Any, Any]] = []
        for index in range(5):
            row.grid_columnconfigure(index, weight=1, uniform="tiles")  # five tiles of one width
            card = tk.Frame(row, bg=c["surface"], highlightbackground=c["border"], highlightthickness=1)
            card.grid(row=0, column=index, sticky="nsew", padx=(0, 0 if index == 4 else 10))
            label = tk.Label(card, text="", bg=c["surface"], fg=c["muted"], font=self.fonts["label"])
            label.pack(anchor="w", padx=12, pady=(10, 0))
            value = tk.Label(card, text="—", bg=c["surface"], fg=c["text"], font=self.fonts["tile"])
            value.pack(anchor="w", padx=12, pady=(0, 10))
            self.tile_values.append((label, value))

        free = self._card(page, fill="x", pady=(12, 0))
        tk.Label(free, text="HANDS-FREE", bg=c["surface"], fg=c["accent"], font=self.fonts["label"]).pack(
            anchor="w", padx=12, pady=(10, 0))
        self.free_text = tk.Label(free, text="", bg=c["surface"], fg=c["text"], font=self.fonts["body"], anchor="w",
                                  justify="left", wraplength=1000)
        self.free_text.pack(anchor="w", padx=12)
        self.free_bar = self.ttk.Progressbar(free, style="Orange.Horizontal.TProgressbar", maximum=1000)
        self.free_bar.pack(fill="x", padx=12, pady=(6, 12))

        chart = self._card(page, fill="both", expand=True, pady=(12, 0))
        legend = tk.Frame(chart, bg=c["surface"])
        legend.pack(fill="x", padx=12, pady=(10, 0))
        tk.Label(legend, text="━ Meowth", bg=c["surface"], fg=c["accent"], font=self.fonts["label"]).pack(side="left")
        tk.Label(legend, text="   ━ Same money in the whole market", bg=c["surface"], fg=c["cyan"],
                 font=self.fonts["label"]).pack(side="left")
        self.chart_range = tk.Label(legend, text="", bg=c["surface"], fg=c["faint"], font=self.fonts["label"])
        self.chart_range.pack(side="right")
        self.canvas = tk.Canvas(chart, bg=c["surface"], highlightthickness=0, height=160)
        self.canvas.pack(fill="both", expand=True, padx=4, pady=(4, 8))
        self.canvas.bind("<Configure>", lambda _event: self._draw_chart(force=True))

    def _build_holdings(self, page: Any) -> None:
        self.holdings = self._table(page, [("Fund", 110, "w"), ("Shares", 130, "e"), ("Average cost", 130, "e"),
                                           ("Price now", 170, "e"), ("Value", 140, "e"), ("Gain", 140, "e")])
        self.holdings.tag_configure("good", foreground=PALETTE["good"])
        self.holdings.tag_configure("bad", foreground=PALETTE["bad"])

    def _build_approvals(self, page: Any) -> None:
        tk, c = self.tk, PALETTE
        self.approvals_note = tk.Label(page, text="", bg=c["bg"], fg=c["muted"], font=self.fonts["body"], anchor="w",
                                       justify="left", wraplength=1000)
        self.approvals_note.pack(fill="x")
        self.approvals_box = tk.Frame(page, bg=c["bg"])
        self.approvals_box.pack(fill="both", expand=True, pady=(10, 0))

    def _build_activity(self, page: Any) -> None:
        self.activity = self._table(page, [("When", 130, "w"), ("Kind", 120, "w"), ("What happened", 760, "w")])

    def _build_money(self, page: Any) -> None:
        """How much of the money that is really in the accounts each bot may use.

        1.5.1: the first choice is the basis. The bots trade from separate accounts, so the default is
        "each bot uses all of its own account"; the 1.5.0 mix is the second option and its slider is
        greyed out unless it is chosen.
        """
        tk, c = self.tk, PALETTE
        choice = self._card(page, fill="x")
        tk.Label(choice, text="WHOSE MONEY", bg=c["surface"], fg=c["accent"], font=self.fonts["label"]).pack(
            anchor="w", padx=12, pady=(10, 0))
        self.basis = tk.StringVar(master=self.root, value=OWN_ACCOUNT)
        self.basis_buttons: dict[str, Any] = {}
        options = tk.Frame(choice, bg=c["surface"])
        options.pack(fill="x", padx=8, pady=(2, 8))
        for value in (OWN_ACCOUNT, SHARED_POOL):
            button = tk.Radiobutton(
                options, text=BASIS_WORDS[value], variable=self.basis, value=value, command=self._money_texts,
                bg=c["surface"], fg=c["text"], selectcolor=c["surface2"], activebackground=c["surface"],
                activeforeground=c["accent"], font=self.fonts["bold"], highlightthickness=0, bd=0, cursor="hand2")
            button.pack(side="left", padx=(4, 18))
            self.basis_buttons[value] = button
        card = self._card(page, fill="x", pady=(10, 0))
        tk.Label(card, text="THE MIX", bg=c["surface"], fg=c["accent"], font=self.fonts["label"]).pack(
            anchor="w", padx=12, pady=(10, 0))
        self.mix_text = tk.Label(card, text="", bg=c["surface"], fg=c["text"], font=self.fonts["tile"], anchor="w")
        self.mix_text.pack(anchor="w", padx=12)
        self.mix = tk.IntVar(master=self.root, value=70)
        self.mix_scale = self._scale(card, self.mix, 0, 100, MIX_STEP)
        self.mix_scale.pack(fill="x", padx=12, pady=(2, 10))
        self.ceiling_vars: dict[str, Any] = {}
        self.ceiling_boxes: dict[str, Any] = {}
        self.ceiling_texts: dict[str, Any] = {}
        for agent in ("Meowth", "Zapp"):
            row = self._card(page, fill="x", pady=(10, 0))
            tk.Label(row, text=f"{agent.upper()}'S CEILING", bg=c["surface"], fg=c["cyan"], font=self.fonts["label"]).pack(
                anchor="w", padx=12, pady=(10, 0))
            line = tk.Frame(row, bg=c["surface"])
            line.pack(fill="x", padx=12, pady=(0, 10))
            var = tk.IntVar(master=self.root, value=NO_CEILING)
            text = tk.Label(line, text="", bg=c["surface"], fg=c["text"], font=self.fonts["bold"], width=16, anchor="w")
            text.pack(side="left")
            self._scale(line, var, 0, NO_CEILING, 1, command=lambda _v, a=agent: self._ceiling_moved(a)).pack(
                side="left", fill="x", expand=True, padx=(8, 12))
            tk.Label(line, text="exact $", bg=c["surface"], fg=c["muted"], font=self.fonts["label"]).pack(side="left")
            box = tk.Entry(line, width=10, bg=c["surface2"], fg=c["text"], insertbackground=c["text"], relief="flat",
                           font=self.fonts["body"])
            box.pack(side="left", padx=(6, 0), ipady=3)
            self.ceiling_vars[agent], self.ceiling_boxes[agent], self.ceiling_texts[agent] = var, box, text
        self.mix.trace_add("write", lambda *_a: self._money_texts())
        bar = tk.Frame(page, bg=c["bg"])
        bar.pack(fill="x", pady=(12, 6))
        self._button(bar, "Save", self._save_money, primary=True).pack(side="left")
        self.money_note = tk.Label(
            bar, bg=c["bg"], fg=c["muted"], font=self.fonts["body"], anchor="w", justify="left", wraplength=880,
            text="Each bot spends only from its own account. This page matters once a bot's own setting says "
                 "to use buying power (Meowth: pot_source; Zapp: budget_source; each in that bot's own settings file) "
                 "and it trades real money.")
        self.money_note.pack(side="left", padx=(12, 0))
        self.money_table = self._table(page, [("Bot", 90, "w"), ("Share", 70, "e"), ("Ceiling", 150, "e"),
                                              ("Money in its account", 180, "e"), ("Limit now", 200, "e"),
                                              ("Last live report", 160, "e")])
        self._money_texts()

    def _scale(self, parent: Any, variable: Any, low: int, high: int, step: int, command: Any = None) -> Any:
        c = PALETTE
        return self.tk.Scale(parent, variable=variable, from_=low, to=high, resolution=step, orient="horizontal",
                             showvalue=False, bg=c["accent"], fg=c["text"], troughcolor=c["surface2"],
                             activebackground=c["accent_dark"], highlightthickness=0, bd=0, sliderrelief="flat",
                             sliderlength=22, command=command)

    def _ceiling_moved(self, agent: str) -> None:
        """The slider was dragged: the exact box follows it."""
        ceiling = ceiling_from_slider(self.ceiling_vars[agent].get())
        box = self.ceiling_boxes[agent]
        box.delete(0, "end")
        if ceiling is not None:
            box.insert(0, f"{ceiling:.0f}")
        self._money_texts()

    def chosen_basis(self) -> str:
        return SHARED_POOL if self.basis.get() == SHARED_POOL else OWN_ACCOUNT

    def _money_texts(self) -> None:
        mix = int(self.mix.get())
        split = self.chosen_basis() == SHARED_POOL
        self.mix_text.configure(
            text=f"Meowth {mix}%   ·   Zapp {100 - mix}%" if split else "No mix: each bot uses all of its own account",
            fg=PALETTE["text"] if split else PALETTE["faint"])
        scale = getattr(self, "mix_scale", None)
        if scale is not None:  # greyed out and not movable unless the owner chose the split
            scale.configure(state="normal" if split else "disabled",
                            bg=PALETTE["accent"] if split else PALETTE["border"])
        for agent, var in getattr(self, "ceiling_vars", {}).items():
            self.ceiling_texts[agent].configure(text=ceiling_words(ceiling_from_slider(var.get())).capitalize())

    def chosen_money(self) -> tuple[int, float | None, float | None]:
        """(mix, Meowth's ceiling, Zapp's ceiling) as the page shows them; the exact box wins over the slider."""
        ceilings = []
        for agent in ("Meowth", "Zapp"):
            typed = self.ceiling_boxes[agent].get()
            ceilings.append(parse_ceiling_box(typed) if typed.strip() else ceiling_from_slider(self.ceiling_vars[agent].get()))
        return int(self.mix.get()), ceilings[0], ceilings[1]

    def _save_money(self, confirm: Callable[[str], bool] | None = None) -> bool:
        try:
            mix, meowth_ceiling, zapp_ceiling = self.chosen_money()
        except ValueError as exc:
            self._notice(f"Not saved: {exc}.")
            return False
        basis = self.chosen_basis()
        question = money_summary(mix, meowth_ceiling, zapp_ceiling, basis)
        if confirm is None:
            from tkinter import messagebox

            def confirm(text: str) -> bool:
                return bool(messagebox.askyesno("Meowth: the bots' money", text, parent=self.root, icon="warning"))
        if not confirm(question):
            self._notice("Nothing was saved.")
            return False
        try:
            save_allocation(mix, meowth_ceiling, zapp_ceiling, self.fleet_folder, basis)
        except (OSError, ValueError) as exc:
            self._notice(f"Not saved: {exc}")
            return False
        self._money_loaded = False  # show what the file now holds
        what = f"Meowth {mix}%, Zapp {100 - mix}%" if basis == SHARED_POOL else "each bot uses all of its own account"
        self._notice(f"Saved: {what}. It applies at each bot's next money check.")
        self.wake.set()
        return True

    def _render_money(self, view: dict | None) -> None:
        if view is not None and not self._money_loaded:
            agents = view.get("agents") or {}
            self.basis.set(SHARED_POOL if view.get("basis") == SHARED_POOL else OWN_ACCOUNT)
            self.mix.set(int(round(_num((agents.get("Meowth") or {}).get("share"), 0.7) * 100 / MIX_STEP) * MIX_STEP))
            for agent, var in self.ceiling_vars.items():
                ceiling = (agents.get(agent) or {}).get("ceiling_usd")
                var.set(slider_from_ceiling(ceiling))
                box = self.ceiling_boxes[agent]
                box.delete(0, "end")
                if ceiling is not None:
                    box.insert(0, f"{ceiling:g}")
            self._money_loaded = True
            self._money_texts()
        rows = money_rows(view)
        if self._changed("money", rows):
            self._fill(self.money_table, rows)

    def _build_fleet(self, page: Any) -> None:
        tk, c = self.tk, PALETTE
        card = self._card(page, fill="x")
        tk.Label(card, text="SHARED CHAT BUDGET", bg=c["surface"], fg=c["cyan"], font=self.fonts["label"]).pack(
            anchor="w", padx=12, pady=(10, 0))
        self.budget_text = tk.Label(card, text="", bg=c["surface"], fg=c["text"], font=self.fonts["tile"], anchor="w")
        self.budget_text.pack(anchor="w", padx=12)
        self.budget_bar = self.ttk.Progressbar(card, style="Cyan.Horizontal.TProgressbar", maximum=1000)
        self.budget_bar.pack(fill="x", padx=12, pady=(6, 12))
        tk.Label(page, text="The bots may talk to each other and to you until the day's amount is used up; then they "
                            "stay quiet until midnight. Safety words such as !stop always work.",
                 bg=c["bg"], fg=c["muted"], font=self.fonts["body"], anchor="w", justify="left", wraplength=1000).pack(
            fill="x", pady=(10, 6))
        self.budget_table = self._table(page, [("Bot", 200, "w"), ("Spent today", 200, "e")])

    def _build_news(self, page: Any) -> None:
        """1.10.0: read-only market news, the Fed/CPI/jobs dates and the owner's Event guard switch."""
        tk, c = self.tk, PALETTE
        side = tk.Frame(page, bg=c["bg"], width=360)
        side.pack(side="right", fill="y", padx=(12, 0))
        side.pack_propagate(False)
        self.news_cards: dict[str, Any] = {}
        for key, title in (("suggestion", "WHAT IT SUGGESTS"), ("upcoming", "COMING UP (YOUR TIME)"),
                           ("guard", "EVENT GUARD (YOURS ONLY)"), ("sources", "SOURCES")):
            card = self._card(side, fill="x", pady=(0, 10))
            tk.Label(card, text=title, bg=c["surface"], fg=c["cyan"] if key != "guard" else c["accent"],
                     font=self.fonts["label"]).pack(anchor="w", padx=12, pady=(10, 0))
            text = tk.Label(card, text="", bg=c["surface"], fg=c["text"], font=self.fonts["body"], anchor="w",
                            justify="left", wraplength=330)
            text.pack(anchor="w", padx=12, pady=(2, 10))
            self.news_cards[key] = text
            if key == "guard":
                tk.Label(card, text=GUARD_RESEARCH, bg=c["surface"], fg=c["faint"], font=self.fonts["label"],
                         anchor="w", justify="left", wraplength=330).pack(anchor="w", padx=12)
                self.guard_button = self._button(card, "Switch the Event guard on...", self._toggle_guard)
                self.guard_button.pack(anchor="w", padx=12, pady=(6, 12))
            if key == "sources":
                self.news_check_button = self._button(card, "Check now", self._check_news)
                self.news_check_button.pack(anchor="w", padx=12, pady=(0, 12))
        holder = self._card(page, side="left", fill="both", expand=True)
        self.news_text = tk.Text(holder, bg=c["surface"], fg=c["text"], font=self.fonts["body"], wrap="word",
                                 relief="flat", bd=0, padx=12, pady=10, cursor="arrow", highlightthickness=0)
        scroll = self.ttk.Scrollbar(holder, orient="vertical", command=self.news_text.yview)
        self.news_text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.news_text.pack(side="left", fill="both", expand=True)
        for level, colour in (("high", c["accent"]), ("medium", c["cyan"]), ("low", c["muted"])):
            self.news_text.tag_configure(level, foreground=colour, font=self.fonts["label"])
        self.news_text.tag_configure("title", font=self.fonts["bold"])
        self.news_text.tag_configure("meta", foreground=c["muted"], font=self.fonts["label"], spacing3=10)
        self.news_text.configure(state="disabled")

    def _render_news(self, view: dict | None) -> None:
        if not hasattr(self, "news_text"):
            return
        lines = news_lines(view)
        if self._changed("news_lines", lines):
            box = self.news_text
            box.configure(state="normal")
            box.delete("1.0", "end")
            if not lines:
                box.insert("end", "No headlines yet. Meowth reads free news sources every 30 minutes while it runs, "
                                  "or press Check now.", "meta")
            for index, (level, title, meta, link) in enumerate(lines):
                box.insert("end", f"{level.upper():<7}", (level,))
                box.insert("end", title + "\n", ("title",))
                if link.startswith(("https://", "http://")):
                    tag = f"link{index}"
                    box.insert("end", "open  ", (tag,))
                    box.tag_configure(tag, foreground=PALETTE["cyan"], underline=True)
                    box.tag_bind(tag, "<Button-1>", lambda _e, url=link: webbrowser.open(url))
                box.insert("end", meta + "\n", ("meta",))
            box.configure(state="disabled")
        side = news_side_text(view)
        if self._changed("news_side", side):
            for key, label in self.news_cards.items():
                label.configure(text=side[key])
            self.guard_button.configure(text=side["guard_button"])

    def _toggle_guard(self, ask: Callable[[str], str | None] | None = None,
                      confirm: Callable[[str], bool] | None = None) -> bool:
        """Only the owner, here, switches the guard. ON needs the typed word GUARD; OFF asks yes/no."""
        on = bool(newsdesk.read_event_guard(str(self.home), "Meowth").get("enabled"))
        try:
            if on:
                if confirm is None:
                    from tkinter import messagebox

                    def confirm(text: str) -> bool:
                        return bool(messagebox.askyesno("Meowth: Event guard", text, parent=self.root))
                if not confirm("Switch the Event guard OFF? Meowth then rebalances on its usual day again."):
                    return False
                words = set_guard(self.home, False)
            else:
                if ask is None:
                    from tkinter import simpledialog

                    def ask(text: str) -> str | None:
                        return simpledialog.askstring("Meowth: Event guard", text, parent=self.root)
                typed = ask("With the guard ON, a monthly rebalance that falls on a Fed decision day waits until the "
                            "next trading day. Sells are never held back.\n\n" + GUARD_RESEARCH +
                            f"\n\nType {newsdesk.GUARD_WORD} to switch it on:")
                if not typed or typed.strip().upper() != newsdesk.GUARD_WORD:
                    self._notice("The Event guard stays OFF.")
                    return False
                words = set_guard(self.home, True, typed)
        except (OSError, ValueError) as exc:
            self._notice(f"Not changed: {exc}")
            return False
        self._notice(words)
        self.wake.set()
        return True

    def _check_news(self) -> None:
        """Read the feeds once from this window (its own thread; the running Meowth is not touched)."""
        self.news_check_button.configure(state="disabled", text="Checking...")

        def work() -> None:
            try:
                newsdesk.NewsDesk(home=str(self.home), agent="Meowth", symbols=lambda: ([], []),
                                  version=__version__).run_once()
                self.inbox.put(("news_done", "News checked."))
            except Exception as exc:  # noqa: BLE001
                self.inbox.put(("news_done", f"News check failed: {type(exc).__name__}"))
            self.wake.set()

        threading.Thread(target=work, name="meowth-news-check", daemon=True).start()

    # ------------------------------------------------------------------ behaviour

    def show(self, name: str) -> None:
        self.page = name
        self.pages[name].tkraise()
        for page, button in self.nav.items():
            button.configure(fg=PALETTE["accent"] if page == name else PALETTE["muted"])

    def _visibility(self, _event: Any = None) -> None:
        try:
            minimised = self.root.state() == "iconic"
        except Exception:
            minimised = False
        self.interval = REFRESH_MINIMISED_SECONDS if minimised else REFRESH_SECONDS
        if not minimised:
            self.wake.set()

    def _poll(self) -> None:
        last_series = 0.0
        while not self.closing.is_set():
            want_series = time.monotonic() - last_series >= SERIES_EVERY_SECONDS
            snapshot = gather(self.api, want_series, self.fleet_folder)
            if snapshot["ok"] and want_series:
                last_series = time.monotonic()
            self.inbox.put(("snapshot", snapshot))
            self.wake.wait(self.interval)
            self.wake.clear()

    def _pump(self) -> None:
        try:
            while True:
                kind, payload = self.inbox.get_nowait()
                if kind == "snapshot":
                    self.render(payload)
                elif kind == "notice":
                    self._notice(payload)
                elif kind == "news_done":  # 1.10.0: tkinter is touched from its own thread only
                    self.news_check_button.configure(state="normal", text="Check now")
                    self._notice(payload)
        except queue.Empty:
            pass
        if not self.closing.is_set():
            self.root.after(150, self._pump)

    def _changed(self, part: str, value: Any) -> bool:
        if self._shown.get(part) == value:
            return False
        self._shown[part] = value
        return True

    def render(self, snapshot: dict) -> None:
        """Draw one snapshot. Each part is redrawn only when what it shows has changed."""
        self.snapshot = snapshot
        if "equity" in snapshot:
            self._series = (snapshot.get("equity") or [], snapshot.get("benchmark") or [])
        key = pill_state(snapshot)
        if self._changed("pill", key):
            text, fill, fore = PILLS[key]
            self.pill.configure(text=text, bg=fill, fg=fore)
        running = bool(snapshot.get("ok"))
        if self._changed("running", running):
            if running:
                self.start_button.pack_forget()
            else:
                self.start_button.pack(side="left", padx=(0, 8), before=self.pause_button)
            self.pause_button.configure(state="normal" if running else "disabled")
            self.halt_button.configure(state="normal" if running else "disabled")
        self._render_budget(snapshot.get("budget"))
        self._render_money(snapshot.get("allocation"))
        self._render_news(snapshot.get("news"))
        if not running:
            self._set_banner(snapshot.get("reason") or NOT_RUNNING)
            self._set_footer(f"Not connected  ·  home {self.home}")
            return
        state = snapshot["state"]
        self._set_banner(self._attention(state))
        equity = _num(state.get("equity_usd"))
        limit = state.get("money_limit") if isinstance(state.get("money_limit"), dict) else {}
        why = str(limit.get("explanation") or "")[:160]
        if self._changed("hero", (equity, state.get("mode"), state.get("pot_cap_usd"), why)):
            self.hero.configure(text=money(equity))
            kind = "real money" if state.get("mode") == "live" else "practice money"
            pot = f"pot {why}" if limit.get("source") == "buying_power" else f"pot limit {money(_num(state.get('pot_cap_usd')))}"
            self.hero_note.configure(text=f"{kind}  ·  {pot}" + (f"  ({why})" if why and limit.get("source") != "buying_power" else ""))
        current = tiles(state)
        if self._changed("tiles", current):
            tones = {"good": PALETTE["good"], "bad": PALETTE["bad"], "": PALETTE["text"]}
            for (label, value), (name, text, tone) in zip(self.tile_values, current):
                label.configure(text=name)
                value.configure(text=text, fg=tones[tone])
        if self._changed("stopped", bool(state.get("stopped"))):
            self.pause_button.configure(text="Allow buying again" if state.get("stopped") else "Pause buying")
        if self._changed("halted", bool(state.get("halted"))):
            self.halt_button.configure(text="Lift the halt" if state.get("halted") else "Halt everything")
        free = hands_free_text(state)
        if self._changed("free", free):
            self.free_text.configure(text=free[0])
            self.free_bar.configure(value=int(free[1] * 1000))
        self._draw_chart()
        rows = holdings_rows(state)
        if self._changed("holdings", rows):
            self._fill(self.holdings, rows, tag=lambda row: "good" if row[5].startswith("+") else
                       "bad" if row[5].startswith("-") else "")
        self._render_approvals(state)
        rows = activity_rows(snapshot.get("activity") or [])
        if self._changed("activity", rows):
            self._fill(self.activity, rows)
        window = state.get("approval_window") if isinstance(state.get("approval_window"), dict) else {}
        market = "trading window open now" if window.get("open_now") else f"next trading window {when_text(window.get('next_open'))}"
        self._set_footer(f"Updated {datetime.now().strftime('%H:%M:%S')}  ·  Meowth {state.get('version', '?')}  ·  {market}")

    @staticmethod
    def _attention(state: dict) -> str:
        parts = []
        if state.get("halted"):
            parts.append("HALTED: nothing is sent to the broker (no buys, no sells) until you lift the halt. Orders "
                         "already at the broker are not cancelled. " + str(state.get("halt_reason") or ""))
        if state.get("needs_attention") and state.get("attention"):
            listed = state["attention"]  # the engine gives a list of sentences
            parts.append("; ".join(str(item) for item in listed) if isinstance(listed, (list, tuple)) else str(listed))
        if state.get("trading_paused"):
            parts.append(f"Trading is paused: {state['trading_paused']}")
        for warning in state.get("config_warnings") or []:
            parts.append(str(warning))
        return "  ·  ".join(parts)[:600]

    def _set_banner(self, text: str) -> None:
        if not self._changed("banner", text):
            return
        if text:
            self.banner.configure(text=text)
            self.banner.pack(fill="x", before=self.body)
        else:
            self.banner.pack_forget()

    def _set_footer(self, text: str) -> None:
        self.footer.configure(text=text)

    def _fill(self, table: Any, rows: list, tag: Callable[[tuple], str] | None = None) -> None:
        table.delete(*table.get_children())
        for row in rows:
            name = tag(row) if tag else ""
            table.insert("", "end", values=row, tags=(name,) if name else ())

    def _draw_chart(self, force: bool = False) -> None:
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        equity, benchmark = self._series
        if not force and not self._changed("chart", (len(equity), equity[-1:] if equity else None, width, height)):
            return
        self._shown["chart"] = (len(equity), equity[-1:] if equity else None, width, height)
        self.canvas.delete("all")
        lines = chart_lines(equity, benchmark, width, height)
        if not lines["equity"]:
            self.canvas.create_text(max(width, 2) // 2, max(height, 2) // 2, fill=PALETTE["faint"], font=self.fonts["body"],
                                    text="The chart starts once Meowth has two days of history.")
            self.chart_range.configure(text="")
            return
        if lines["benchmark"]:
            self.canvas.create_line(*lines["benchmark"], fill=PALETTE["cyan"], width=1)
        self.canvas.create_line(*lines["equity"], fill=PALETTE["accent"], width=2)
        self.chart_range.configure(text=f"{money(lines['low'])} to {money(lines['high'])}  ·  {len(equity)} days")

    def _render_approvals(self, state: dict) -> None:
        tk, c = self.tk, PALETTE
        waiting = [item for item in (state.get("pending_approvals") or []) if isinstance(item, dict) and item.get("id")]
        key = [(item["id"], item.get("expires_at")) for item in waiting]
        count = len(waiting)
        self.nav["Approvals"].configure(text=f"Approvals ({count})" if count else "Approvals")
        if not self._changed("approvals", key):
            return
        for child in self.approvals_box.winfo_children():
            child.destroy()
        self.approvals_note.configure(text=(
            "These orders wait for your yes. A yes is good until the end of the next trading window."
            if count else "Nothing is waiting for you."))
        for item in waiting:
            headline, details = approval_text(item)
            card = self._card(self.approvals_box, fill="x", pady=(0, 10))
            words = tk.Frame(card, bg=c["surface"])
            words.pack(side="left", fill="x", expand=True, padx=12, pady=10)
            tk.Label(words, text=headline, bg=c["surface"], fg=c["text"], font=self.fonts["tile"], anchor="w").pack(anchor="w")
            tk.Label(words, text=details, bg=c["surface"], fg=c["muted"], font=self.fonts["label"], anchor="w").pack(anchor="w")
            live = isinstance(item.get("order"), dict) and item["order"].get("mode") == "live"
            self._button(card, "Deny", lambda i=item["id"]: self._decide(i, "deny", False, "")).pack(
                side="right", padx=(0, 12))
            self._button(card, "Approve", lambda i=item["id"], real=live, what=headline: self._decide(i, "approve", real, what),
                         primary=True).pack(side="right", padx=(0, 8))

    def _render_budget(self, view: dict | None) -> None:
        headline, share, people = budget_text(view)
        if not self._changed("budget", (headline, share, people)):
            return
        self.budget_text.configure(text=headline)
        self.budget_bar.configure(value=int(share * 1000))
        self._fill(self.budget_table, people)

    # ------------------------------------------------------------------ actions (each on its own short thread)

    def _act(self, work: Callable[[], str]) -> None:
        def run() -> None:
            try:
                message = work()
            except ApiError as exc:
                message = f"That did not go through: {exc}"
            except Exception as exc:  # an action must never take the window down
                log.exception("Window action failed")
                message = f"That did not go through: {exc}"
            if message:
                self.inbox.put(("notice", message))
            self.wake.set()

        threading.Thread(target=run, name="meowth-window-action", daemon=True).start()

    def _notice(self, text: str) -> None:
        self._set_footer(text)

    def _decide(self, approval_id: str, action: str, real_money: bool, what: str) -> None:
        if action == "approve" and real_money:
            from tkinter import messagebox

            if not messagebox.askyesno("Real money", f"{what}\n\nThis order uses real money. Approve it?", parent=self.root):
                return

        def work() -> str:
            answer = self.api.post(f"/api/approvals/{approval_id}/{action}")
            return f"Order {answer.get('status', action)}." if isinstance(answer, dict) else ""

        self._act(work)

    def _toggle_buying(self) -> None:
        stopped = bool(self.snapshot.get("ok") and self.snapshot["state"].get("stopped"))

        def work() -> str:
            self.api.post("/api/resume" if stopped else "/api/stop")
            return "Buying is allowed again." if stopped else "Buying is paused. Selling still works."

        self._act(work)

    def _toggle_halt(self) -> None:
        from tkinter import messagebox

        halted = bool(self.snapshot.get("ok") and self.snapshot["state"].get("halted"))
        if halted:
            question = ("Lift the halt?\n\nMeowth may send orders again, inside every limit. If Meowth halted itself, "
                        "compare with the Robinhood app first.")
        else:
            question = ("Halt everything?\n\nMeowth will send NOTHING to the broker: no buys, no sells, no liquidation, "
                        "until you lift the halt. Orders already at the broker are not cancelled.")
        if not messagebox.askyesno("Meowth", question, parent=self.root, icon="warning"):
            return

        def work() -> str:
            self.api.post("/api/unhalt" if halted else "/api/halt")
            return "The halt is lifted." if halted else "HALTED. Nothing is sent to the broker."

        self._act(work)

    def _start(self) -> None:
        started = start_meowth(self.home)
        self._notice("Starting Meowth: its own window opens; this one connects in a few seconds." if started
                     else f"start_meowth.bat was not found in {self.home}.")

    def _open_web(self) -> None:
        link = self.api.web_link()
        if link is None:
            self._notice(NOT_RUNNING)
            return
        webbrowser.open(link)

    def close(self) -> None:
        self.closing.set()
        self.wake.set()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main(home: Path, page: str | None = None) -> int:
    """Open the window for this home folder (on `page` when given); returns when it is closed."""
    try:
        import tkinter  # noqa: F401
    except ImportError:
        print("This Python has no tkinter, so the window cannot open. Use open_dashboard.bat instead.")
        return 1
    if os.name == "nt":
        try:  # sharp text on high-resolution screens
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    win = Window(Path(home))
    if page in PAGES:
        win.show(page)
    win.run()
    return 0
