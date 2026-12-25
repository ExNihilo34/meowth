"""The long-running process behind `python -m meowth run`.

One trading process per home folder (an OS file lock; a second `run` exits with code 3, and the
one-off trading commands hand their request to the running process instead of trading beside
it). It writes the heartbeat, serves the dashboard on 127.0.0.1, works on the monthly rebalance
until it is finished, and writes one snapshot and one ledger backup a day.
"""

from __future__ import annotations

import json
import logging
import os
import re
import signal
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import __version__, heartbeat, proposals, scheduler
from .app import (
    HomePaths,
    Runtime,
    _fleet_metric_line,
    append_fleet_metric,
    append_metric,
    build_runtime,
    dashboard_port,
    ensure_home,
    fleet_metric_on_day,
    previous_month,
    setup_logging,
    write_private,
)
from .dashboard import DashboardApp, bind_server, new_token
from .engine import IN_FLIGHT
from .util import (
    atomic_write_json, atomic_write_text, external_actions_blocked, load_env_file, parse_ts, read_bytes_with_retry, read_json, setting, utc_now,
)

log = logging.getLogger(__name__)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_ALREADY_RUNNING = 3
SHUTDOWN_FILE = "SHUTDOWN"
STOPPED_ON_PURPOSE_FILE = "stopped_on_purpose"  # 1.4.0, in data/: left by a polite stop so the watchdog stays out
TICK_SECONDS = 5.0
POWER_WATCH_SECONDS = 60.0  # 1.7.1: how often the broker's buying power is read in live mode
HEARTBEAT_SECONDS = 30.0  # the contract asks for one at least every 60 seconds
TICK_STALL_SECONDS = 600.0  # 1.4.0: no finished tick for this long = the loop hangs; the heartbeat is held back
WATCHDOG_STALE_SECONDS = 900.0  # 1.4.0: the watchdog command treats a heartbeat older than this as "not running"
BACKUPS_KEPT = 30
ATTEMPT_GAP_SECONDS = 60.0  # between two tries at an unfinished monthly rebalance
QUIET_GAP_SECONDS = 300.0  # ... when the last try changed nothing
SLOW_GAP_SECONDS = 1800.0  # ... when only a setting or needs-attention keeps the month open (one positions read per try)
SNAPSHOT_RETRY_SECONDS = 600.0
REQUEST_WAIT_SECONDS = 90.0
REQUEST_MAX_AGE_SECONDS = 120.0  # a request older than this (or dated in the future) is never carried out
ANSWER_KEPT_SECONDS = 3600.0  # 2.2.0: an answer file its asker never fetched
_REQUEST_NAME = re.compile(r"^[0-9a-f]{32}\.json$")
_MONTH_STATES = ("started", "done", "ended", "reopened")
_SOLD = ("filled", "submitted", "open", "uncertain", "sent", "closed")
_RETRY_LATER = ("stop", "attention", "daily_limit", "market_closed")
EQUITY_RETRY_SECONDS = 60.0  # the daily equity_usd fleet metric is tried at most once a minute until written
CHAT_TIMEOUT_SECONDS = 20.0  # one model try; with one retry a reply is posted or dropped within about 45 seconds
CHAT_MAX_RETRIES = 1


class HomeLock:
    """An exclusive, crash-safe lock on a home folder (released by the OS if the process dies)."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._handle = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        handle, self._handle = self._handle, None
        if handle is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:  # pragma: no cover - the OS releases it on close anyway
            pass
        finally:
            handle.close()


# --------------------------------------------------------------------------- trading requests


def month_marker(runtime: Runtime, statuses: tuple[str, ...]) -> tuple[str, str] | None:
    """(month, status) of the newest 'rebalance' activity row with one of these statuses.

    Rows of dry runs and of real runs are kept apart.
    """
    dry = runtime.engine.is_dry_run()
    for entry in runtime.ledger.activity(limit=200, kind="rebalance"):
        data = entry["data"]
        if bool(data.get("dry_run")) == dry and data.get("status") in statuses and isinstance(data.get("month"), str):
            return data["month"], data["status"]
    return None


def month_state(runtime: Runtime, month: str) -> str | None:
    """Where this month's run stands: 'started', 'done', 'ended' (by a liquidation), 'reopened', or None."""
    marker = month_marker(runtime, _MONTH_STATES)
    return marker[1] if marker is not None and marker[0] == month else None


def _mark_month(runtime: Runtime, month: str, status: str, text: str, now: datetime) -> None:
    runtime.ledger.log(
        "rebalance", text,
        {"month": month, "status": status, "dry_run": runtime.engine.is_dry_run(), "mode": runtime.mode},
        ts=now.isoformat(),
    )


def end_month(runtime: Runtime, now: datetime | None = None) -> None:
    """After an owner liquidation: no further automatic buying this month, and say how to start again."""
    moment = now or utc_now()
    month = scheduler.month_key(moment)
    if runtime.engine.is_dry_run() or month_state(runtime, month) == "ended":
        return
    _mark_month(
        runtime, month, "ended",
        f"You liquidated, so Meowth buys nothing more by itself in {month}. To start again this month run: "
        f'python -m meowth rebalance --home "{runtime.paths.home}"',
        moment,
    )


def carry_out(runtime: Runtime, command: str, symbol: str | None = None, now: datetime | None = None, **details: Any) -> dict:
    """Carry out one owner command for a home: 'rebalance', 'liquidate' or 'settle'.

    Used by the one-off commands (when they hold the home's lock) and by the running process
    (for requests handed to it). Returns {"ok", "message", "results"}; ok is False when the
    command could not do what was asked.
    """
    engine = runtime.engine
    moment = now or utc_now()
    if command == "settle":  # a statement about the books; allowed even when trading is paused
        try:
            answer = engine.settle_order(
                str(details.get("ref") or ""), bool(details.get("filled")), details.get("quantity"), details.get("price"),
                details.get("fee_usd") or 0.0, confirm=bool(details.get("confirm")),
                force=bool(details.get("force")), undo=bool(details.get("undo")),
            )
        except ValueError as exc:
            return {"ok": False, "results": [], "message": f"Nothing was recorded: {exc}."}
        return {"ok": True, "results": [], "message": answer["message"]}
    if command == "plan":  # 1.9.9: the plan only; no order method is reachable from here
        if not runtime.history.may_read_for_plan(moment):
            return {"ok": False, "results": [], "plan": None, "message": (
                "No plan right now: Meowth keeps today's remaining price-history requests for the real rebalance. "
                "Try again later (the plan is free once this month's prices are loaded)."
            )}
        plan = engine.preview_plan(moment.isoformat(), left_out=tuple(getattr(runtime.history, "left_out", ()) or ()))
        return {"ok": bool(plan.get("ok")), "results": [], "plan": plan, "message": plan.get("message", "")}
    if runtime.paused:
        return {"ok": False, "results": [], "message": f"Nothing was traded: {engine.trading_paused_reason}."}
    if command == "rebalance":
        off_hours = bool(getattr(engine.cfg, "extended_hours", False)) and scheduler.off_hours_session(moment) is not None
        if runtime.mode == "live" and not engine.is_dry_run() and not scheduler.market_is_open(moment) and not off_hours:
            return {
                "ok": False, "results": [],
                "message": "Nothing was traded: the stock market is closed. Real orders are only sent during "
                "regular trading hours (9:30 to 16:00 New York time on trading days).",
            }
        month = scheduler.month_key(moment)
        if not engine.is_dry_run():
            engine.retire_stale_approvals(moment.strftime("%Y-%m"))
            if month_state(runtime, month) in ("done", "ended"):
                # The owner asked: the month's run is open again and the loop carries it to the end.
                _mark_month(runtime, month, "reopened", f"The {month} rebalance was started again on the owner's request", moment)
        started = time.monotonic()
        results = runtime.rebalance(moment.isoformat())
        record_rebalance_runtime(runtime.paths, time.monotonic() - started)
        failed = [item for item in results if item["status"] == "error"]
        message = f"Nothing was done: {engine.last_skip}." if engine.last_skip else ""
        return {"ok": not failed and not engine.last_skip, "results": results, "message": message}
    if command == "liquidate":
        results = engine.liquidate(symbol)
        bad = [item for item in results if item["status"] in ("error", "refused", "rejected")]
        message = ""
        if bad:
            message = "Not everything was sold: " + "; ".join(f"{item['symbol']}: {item['reason']}" for item in bad)
        if any(item["status"] in _SOLD for item in results):
            end_month(runtime, moment)
        return {"ok": not bad, "results": results, "message": message}
    return {"ok": False, "results": [], "message": f"unknown command {command!r}"}


def record_rebalance_runtime(paths: HomePaths, seconds: float) -> None:
    """One rebalance_runtime_s fleet metric line for a rebalance that was carried out."""
    append_fleet_metric(paths, "rebalance_runtime_s", round(max(seconds, 0.0), 3))


UNFINISHED_TEXT = ("Meowth took the request and is still working on it. Do not ask again: look at Activity in a minute "
                   "to see what was done.")


def hand_over(
    paths: Any, command: str, symbol: str | None, wait_seconds: float = REQUEST_WAIT_SECONDS, **details: Any
) -> dict | None:
    """Leave an owner command for the running process and wait for its answer.

    Returns the answer, or None when the running process did not take the request in time (it is then withdrawn, so
    it cannot be carried out later by surprise). 2.10.0: a request that WAS taken but is not finished gives
    ok = False, unfinished = True and says so: it may still be carried out, so it must not be asked for again.
    """
    withdrawn = False
    request_id = uuid.uuid4().hex
    paths.requests.mkdir(parents=True, exist_ok=True)
    request = paths.requests / f"{request_id}.json"
    answer = paths.requests / f"{request_id}.result.json"
    atomic_write_json(
        request,
        {"command": command, "symbol": symbol, "asked": utc_now().isoformat(), "wait": wait_seconds, "details": details},
    )
    try:
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            result = read_json(answer)
            if isinstance(result, dict):
                try:
                    answer.unlink(missing_ok=True)
                except OSError:  # 2.2.0: still held by the writer or a virus scanner. The answer counts, not its file
                    log.info("The answer file %s could not be removed yet", answer.name)
                return result
            time.sleep(0.2)
        try:
            request.unlink()
            withdrawn = True
        except FileNotFoundError:  # taken: one last look, then the truth
            for _again in range(5):  # 2.14.0: a request that came too late is answered at once; give that a moment
                result = read_json(answer)
                if isinstance(result, dict):
                    try:
                        answer.unlink(missing_ok=True)
                    except OSError:
                        log.info("The answer file %s could not be removed yet", answer.name)
                    return result
                time.sleep(0.2)
            return {"ok": False, "unfinished": True, "results": [], "message": UNFINISHED_TEXT}
        except OSError:  # held for a moment; by its own time limit it is too old to be carried out now
            pass
        return None
    finally:  # also on Ctrl+C: a request nobody waits for is never left behind
        if not withdrawn:
            try:
                request.unlink()
            except OSError:
                pass  # the running process took it; its answer is in the activity log


class Loop:
    """The periodic work of a running Meowth, one `tick` at a time (the clock is injected)."""

    def __init__(self, runtime: Runtime, clock: Callable[[], datetime] = utc_now, notify: Callable[[str], None] | None = None) -> None:
        self.runtime = runtime
        self.clock = clock
        self.notify = notify
        self._attempt_at: float | None = None
        self._attempt_changed = True
        self._signature: Any = None
        self._seen_approved: set[str] = set()
        self._liquidations: set[str] | None = None  # liquidation sells already accounted for
        self._slow = False  # only a setting or needs-attention keeps the month open: try every 30 minutes
        self._attention_seen = False
        self._reopen_cash: float | None = None  # 1.7.2: the cash figure at the last look at a finished month
        self._snapshot_day: str | None = None
        self._snapshot_try: float | None = None
        self._backup_day: str | None = None
        self._last_sync = 0.0
        self._last_reconcile = 0.0
        self._last_power = 0.0  # 1.7.1: the once-a-minute read of the broker's buying power
        self._last_power_sync = 0.0
        self._generation: int | None = None
        self._lines: dict[str, str] = {}
        self._notices: dict[str, str] = {}
        self._equity_day: str | None = None  # the UTC day the equity_usd fleet metric is known to be written
        self._equity_try: float | None = None
        self.login: Any = None  # 1.9.7: the day-before Robinhood sign-in reminder (login_watch), set up by run()
        self.partner: Any = None  # 1.7.0: Meowth's side of the partnership with Zapp (partner_side.build), or None
        self.last_tick_done = time.monotonic()  # 1.4.0: the heartbeat is held back when this stops moving

    # ------------------------------------------------------------------ small helpers

    def _dry(self) -> bool:
        return self.runtime.engine.is_dry_run()

    def _marker(self, status: str) -> str | None:
        """YYYY-MM of the newest 'rebalance' activity row with this status (dry and real kept apart)."""
        marker = month_marker(self.runtime, (status,))
        return marker[0] if marker is not None else None

    def done_month(self) -> str | None:
        """The last month whose run is over: finished, or ended by an owner liquidation (and not reopened)."""
        reopened = None
        for entry in self.runtime.ledger.activity(limit=200, kind="rebalance"):
            data = entry["data"]
            if bool(data.get("dry_run")) != self._dry() or not isinstance(data.get("month"), str):
                continue
            if data.get("status") == "reopened" and reopened is None:
                reopened = data["month"]
            elif data.get("status") in ("done", "ended") and data["month"] != reopened:
                return data["month"]
        return None

    def _tell(self, text: str) -> None:
        if self.notify is None:
            return
        try:
            self.notify(text)
        except Exception as exc:
            log.warning("Notice could not be sent: %s", exc)

    def _line(self, key: str, kind: str, message: str, now: datetime, data: dict | None = None) -> bool:
        """Write an activity line once per subject and wording. True when it was written."""
        if self._lines.get(key) == message:
            return False
        self._lines[key] = message
        self.runtime.ledger.log(kind, message, data, ts=now.isoformat())
        return True

    def _notice(self, key: str, text: str | None) -> None:
        if text:
            self._notices[key] = text
        else:
            self._notices.pop(key, None)
        self.runtime.notices[:] = list(self._notices.values())

    # ------------------------------------------------------------------ the monthly rebalance

    @staticmethod
    def _unfinished(results: list[dict]) -> list[str]:
        """Plain-language reasons why a rebalance attempt is not the end of the month's work."""
        counts: dict[str, int] = {}
        for item in results:
            if item["status"] in IN_FLIGHT or item["status"] == "error":
                counts[item["status"]] = counts.get(item["status"], 0) + 1
            elif item.get("blocked_by") in _RETRY_LATER:
                counts[item["blocked_by"]] = counts.get(item["blocked_by"], 0) + 1
            elif item["status"] in ("skipped", "refused", "denied", "rejected", "closed"):
                counts[item["status"]] = counts.get(item["status"], 0) + 1
        words = {
            "skipped": "{n} order(s) were already handled today and are looked at again on the next trading day",
            "refused": "{n} order(s) were refused by a limit (see the activity log)",
            "denied": "{n} order(s) were denied by you",
            "rejected": "{n} order(s) were refused by the broker's review today",
            "closed": "{n} order(s) were closed at the broker without filling",
            "pending_approval": "{n} order(s) wait for your approval",
            "waiting_for_sells": "{n} buy(s) wait for the sells before them to finish",
            "waiting_for_check": "{n} order(s) wait until the first real order has been checked",
            "halt": "{n} order(s) are held back because Meowth is halted",
            "open": "{n} order(s) are still open at the broker",
            "submitted": "{n} order(s) were sent and are not filled yet",
            "uncertain": "{n} order(s) have an unknown outcome and are being looked up",
            "not_found": "{n} order(s) will be sent again",
            "error": "{n} order(s) could not be sent",
            "stop": "{n} buy(s) are held back because Stop is on",
            "attention": "{n} buy(s) are held back because Meowth needs attention",
            "daily_limit": "{n} order(s) are over today's order limit",
            "market_closed": "{n} order(s) wait for the market to open",
        }
        return [words[key].format(n=count) for key, count in counts.items()]

    def liquidation_upkeep(self, now: datetime) -> None:
        """An owner liquidation ends the month's run. Runs before requests, so a later `rebalance` reopens it."""
        if self._owner_liquidated():
            end_month(self.runtime, now)

    def _owner_liquidated(self) -> bool:
        """True when a liquidation sell went out (dashboard or any other way) since the last look.

        Read from the ledger, so no entry point can be missed. The first look only notes what
        is already there: liquidations made before this process started ended their month then.
        """
        first, sold = self._liquidations is None, False
        seen = self._liquidations = self._liquidations or set()
        for entry in self.runtime.ledger.activity(limit=50, kind="liquidate"):
            ref = entry["data"].get("ref_id")
            if not ref or ref in seen:
                continue
            seen.add(ref)
            state = self.runtime.ledger.order_state(ref)
            sold = sold or (state is not None and state["status"] not in ("retry", "error", "rejected"))
        return sold and not first

    def _event_guard_holds(self, now: datetime, month: str) -> bool:
        """1.10.0: with the owner's Event guard ON (Meowth window, News tab; data/owner/event_guard.json), a month's
        automatic rebalance does not START on a scheduled Fed decision day (New York date); it starts on the next
        trading day as usual. A run that already started is never held, and 'Rebalance now' is never held. Any
        error: nothing is held (Meowth works as before)."""
        try:
            from . import newsdesk

            if month_state(self.runtime, month) in ("started", "reopened"):
                return False
            cfg = newsdesk.read_event_guard(str(self.runtime.paths.home), "Meowth")
            if not newsdesk.guard_skips_rebalance_today(scheduler.new_york_day(now), cfg):
                return False
        except Exception as exc:  # the guard must never stop Meowth
            log.warning("Event guard check failed (%s); rebalancing as usual", type(exc).__name__)
            return False
        text = (f"The {month} rebalance waits until the next trading day: today is a Fed decision day and your "
                "Event guard is ON")
        if self._line(f"guard-{scheduler.new_york_day(now).isoformat()}", "rebalance", text, now,
                      {"month": month, "status": "waiting", "dry_run": self._dry(), "event_guard": True}):
            self._tell("Meowth: " + text)
        self._notice("month", text)
        return True

    def monthly(self, now: datetime) -> bool:
        """Work on this month's rebalance until it is finished. True when an attempt was made.

        Runs inside the window on ANY trading day of the month while the month is not done, so a
        PC that was off on the first trading day catches up on the next one.
        """
        runtime, engine = self.runtime, self.runtime.engine
        month = scheduler.month_key(now)
        if month_state(runtime, month) == "ended":
            if not self._dry():  # a yes given to an order of the ended run is never left unused without a word
                engine.void_approvals("this month's run ended when you liquidated")
            self._notice(
                "month",
                f"You liquidated, so Meowth buys nothing more by itself in {month}. To start again this month run: "
                f'python -m meowth rebalance --home "{runtime.paths.home}"',
            )
            return False
        self._auto_reopen(now, month)  # 1.7.2: money that arrived after the month finished is not left waiting
        if not scheduler.monthly_run_due(now, self.done_month()) and not self._off_hours_due(now):
            return False
        if self._event_guard_holds(now, month):  # 1.10.0: the owner's Event guard (OFF unless he switched it on)
            return False
        day = scheduler.new_york_day(now).isoformat()
        if runtime.paused:
            text = f"The {month} rebalance is waiting: {engine.trading_paused_reason}"
            if self._line(f"wait-{day}", "rebalance", text, now, {"month": month, "status": "waiting", "dry_run": self._dry()}):
                self._tell("Meowth: " + text)
            self._notice("month", text)
            return False

        approved = {item["id"] for item in engine.approved_waiting()}
        fresh = approved - self._seen_approved
        gap = ATTEMPT_GAP_SECONDS if self._attempt_changed else QUIET_GAP_SECONDS
        if self._slow and engine.needs_attention() == self._attention_seen:
            gap = SLOW_GAP_SECONDS
        mono = time.monotonic()
        if not fresh and self._attempt_at is not None and mono - self._attempt_at < gap:
            return False
        self._attempt_at = mono
        self._seen_approved |= approved

        try:
            engine.plan_rebalance()
        except Exception as exc:  # prices unreadable: nothing is placed; tried again later
            text = f"The {month} rebalance is waiting, no order placed: prices cannot be read ({exc})"
            self._line(f"wait-{day}", "rebalance", text, now, {"month": month, "status": "waiting", "dry_run": self._dry()})
            self._notice("month", text)
            self._attempt_changed = False
            return False

        if month_state(runtime, month) is None:
            if not self._dry():
                engine.retire_stale_approvals(now.strftime("%Y-%m"))
            _mark_month(runtime, month, "started", f"Monthly rebalance for {month} started", now)

        # Under the lock a liquidation takes: one that landed since this tick began is seen here, and
        # one that comes now waits until this attempt is over. So a liquidation is never followed by a buy.
        with engine.trading():
            if self._owner_liquidated():
                end_month(runtime, now)
            if month_state(runtime, month) == "ended":
                return False
            return self._attempt(now, month)

    def _money_since_done(self, month: str) -> float:
        """Deposits minus withdrawals recorded since this month's rebalance was last marked finished."""
        total = 0.0
        # In the order the lines were written (not by their timestamps): everything above the 'done' line.
        for entry in self.runtime.ledger.activity_as_written(("rebalance", "deposit", "withdrawal")):
            kind, data = entry["kind"], entry["data"]
            if kind == "rebalance":
                if bool(data.get("dry_run")) == self._dry() and data.get("month") == month and data.get("status") == "done":
                    return round(total, 2)
                continue
            amount = data.get("amount_usd")
            if isinstance(amount, (int, float)) and not isinstance(amount, bool):
                total += float(amount) if kind == "deposit" else -float(amount)
        return 0.0  # no 'done' line for this month in the last 500 lines: nothing is known to be new

    def _auto_reopen(self, now: datetime, month: str) -> bool:
        """1.7.2: open a finished month again when the owner's rule says so. True when it was reopened.

        Only inside the trading window, only a month that is 'done' (an owner liquidation ends a month for
        good), never in a dry run, and never while trading is paused, stopped or halted. The rule
        (scheduler.finished_month_reopens) is asked once per cash figure: after a look, it is asked again only
        when the cash has moved by min_trade_usd, so a reopened month that finds nothing to do cannot loop.
        """
        runtime, engine = self.runtime, self.runtime.engine
        if self._dry() or runtime.paused or month_state(runtime, month) != "done":
            return False
        if not scheduler.in_rebalance_window(now) or engine.stopped() or engine.halted():
            return False
        cash = float(runtime.ledger.cash_usd())
        least = float(engine.cfg.min_trade_usd)
        if self._reopen_cash is not None and abs(cash - self._reopen_cash) < max(least, 0.01):
            return False
        self._reopen_cash = cash
        fresh = self._money_since_done(month)
        if not scheduler.finished_month_reopens(cash, fresh, least):
            return False
        text = f"The {month} rebalance was opened again by itself: ${cash:,.2f} is waiting to be invested"
        if fresh > 0:
            text += f" (${fresh:,.2f} arrived after the month was finished)"
        _mark_month(runtime, month, "reopened", text, now)
        self._attempt_at = None  # looked at right away
        self._tell("Meowth: " + text + ".")
        return True

    def _off_hours_due(self, now: datetime) -> bool:
        """1.6.0: live mode with extended_hours = true: the unfinished month is also worked on in Robinhood's
        pre-market, after-hours and overnight sessions (whole-share limit orders only; the engine decides which)."""
        runtime = self.runtime
        if runtime.mode != "live" or self._dry() or not getattr(runtime.engine.cfg, "extended_hours", False):
            return False
        done = self.done_month()
        if done is not None and done >= scheduler.month_key(now):
            return False
        return scheduler.off_hours_session(now) is not None

    def _attempt(self, now: datetime, month: str) -> bool:
        """One try at the month's rebalance (the caller holds the trading lock)."""
        runtime, engine = self.runtime, self.runtime.engine
        started = time.monotonic()
        results = runtime.rebalance(now.isoformat())
        runtime_s = time.monotonic() - started
        record_rebalance_runtime(runtime.paths, runtime_s)
        counts: dict[str, int] = {}
        for item in results:
            counts[item["status"]] = counts.get(item["status"], 0) + 1
        append_metric(
            runtime.paths, "rebalance", orders=len(results), statuses=counts,
            runtime_s=round(runtime_s, 3), mode=runtime.mode, dry_run=self._dry(),
        )
        signature = sorted((item["symbol"], item["side"], item["status"]) for item in results)
        self._attempt_changed = signature != self._signature
        self._signature = signature

        # The month is over only when a fresh plan is empty, nothing is open and no approval waits.
        # An attempt that was skipped, or that left anything to do, is never "finished".
        night = self._off_hours_due(now) and not scheduler.market_is_open(now)
        stopped_by = (None, "attention", "market_closed") if night else (None, "attention")  # 1.6.0: at night, waiting is quiet
        held = [item for item in results if item["status"] == "refused" and item.get("blocked_by") in stopped_by]
        quiet = len(held) == len(results)  # this try sent nothing: every planned order is stopped by a setting or attention
        if self._dry() or engine.last_skip:
            finished, why = engine.last_skip is None, engine.last_skip or ""
        else:  # when nothing went out since rebalance compared the books (under this lock), they are not read again
            finished, why = engine.month_settled(now.isoformat(), books_fresh=quiet)
        self._attention_seen = engine.needs_attention()
        self._slow = not finished and not self._dry() and not engine.last_skip and quiet and (
            bool(results) or self._attention_seen
        )
        if self._slow and runtime.mode == "live":  # this try is the one positions read of the half hour
            engine.sync_live_cash(books_fresh=True)
            self._last_sync = time.monotonic()
        if not finished:
            if engine.last_skip:
                reasons = [f"this try did nothing ({engine.last_skip})"]
            else:
                reasons = self._unfinished(results) or [why]
            text = f"The {month} rebalance is not finished: " + "; ".join(reasons)
            if self._line(f"progress-{month}", "rebalance", text, now, {"month": month, "status": "working", "dry_run": self._dry()}):
                if counts.get("pending_approval"):
                    self._tell(f"Meowth: {counts['pending_approval']} order(s) are waiting for your approval.")
            self._notice("month", text)
            return True

        _mark_month(runtime, month, "done", f"Monthly rebalance for {month} finished", now)
        self._notice("month", None)
        self.review(now)
        return True

    def month_end_notice(self, now: datetime) -> None:
        """Say so, once, when last month's rebalance never finished."""
        last = previous_month(scheduler.to_new_york(now))
        if self.done_month() is not None and self.done_month() >= last:
            return
        if self._marker("unfinished") == last:
            return
        started = self._marker("started") == last
        if not started:
            first = self.runtime.ledger.activity_first_ts()
            if first is None or first[:7] >= last:
                return  # Meowth did not exist for all of last month: nothing was missed
        text = (
            f"The {last} rebalance did not finish before the month ended"
            if started else
            f"No rebalance happened in {last}: Meowth was not running (or the PC was asleep) during market hours"
        )
        self.runtime.ledger.log(
            "rebalance", text, {"month": last, "status": "unfinished", "dry_run": self._dry()}, ts=now.isoformat()
        )
        self._notice("last-month", text + ". This month's rebalance starts from today's targets.")
        self._tell("Meowth: " + text + ".")

    # ------------------------------------------------------------------ upkeep

    def connection_upkeep(self) -> None:
        """After a reconnect: check the account again and settle open orders before anything else."""
        connection = self.runtime.connection
        if connection is None:
            return
        generation = connection.generation()
        if self._generation is None:
            self._generation = generation
            return
        if generation != self._generation:
            self._generation = generation
            log.info("The Robinhood connection is back; settling open orders first")
            engine = self.runtime.engine
            engine.recheck_gate()
            if self.runtime.mode == "live":
                engine.reconcile_open()
                engine.check_books()
        self._notice("connection", None if connection.connected() else "Not connected to Robinhood right now; Meowth keeps trying.")

    def live_upkeep(self) -> None:
        """Live mode: settle open orders, compare the books, and keep ledger cash in line."""
        if self.runtime.mode != "live":
            return
        engine = self.runtime.engine
        mono = time.monotonic()
        if mono - self._last_reconcile >= 60.0 and self.runtime.ledger.open_orders():
            self._last_reconcile = mono
            engine.reconcile_open()
        # While the month is in the slow state its tries (every 30 minutes) compare the books; this
        # sync then only runs when no try has done so for longer, for example outside the window.
        if mono - self._last_sync >= (SLOW_GAP_SECONDS + QUIET_GAP_SECONDS if self._slow else 300.0):
            self._last_sync = mono
            engine.sync_live_cash()  # checks the books first; records nothing while anything is open or unclear
        # 1.7.1: the broker's buying power is read once a minute, so what Meowth shows and plans with is never
        # older than that. When it differs from the books, the books are brought in line at once (at most
        # every two minutes) instead of at the next five-minute sync.
        if mono - self._last_power >= POWER_WATCH_SECONDS:
            self._last_power = mono
            power = engine.watch_buying_power()
            if (power is not None and abs(power - self.runtime.ledger.cash_usd()) >= 0.01
                    and mono - self._last_power_sync >= 2 * POWER_WATCH_SECONDS):
                self._last_power_sync = mono
                self._last_sync = mono
                engine.sync_live_cash()

    def requests(self, now: datetime) -> None:
        """Carry out trading requests left by the one-off commands."""
        folder = self.runtime.paths.requests
        if not folder.is_dir():
            return
        for path in sorted(folder.glob("*.json")):
            if path.name.endswith(".result.json"):  # an answer nobody fetched is thrown away after a while
                try:
                    if time.time() - path.stat().st_mtime > ANSWER_KEPT_SECONDS:
                        path.unlink()
                except OSError:
                    pass
                continue
            try:
                raw = read_bytes_with_retry(path)
            except OSError:  # 2.7.0: Windows holds a new file for a moment. Not read = not thrown away: next round
                continue
            try:
                request = json.loads(raw.decode("utf-8"))
            except (ValueError, RecursionError):
                request = None
            try:
                path.unlink()
            except OSError:
                continue  # withdrawn by the command that left it
            if not _REQUEST_NAME.match(path.name) or not isinstance(request, dict):
                continue  # not a file one of Meowth's own commands writes
            try:
                age = (utc_now() - parse_ts(request.get("asked"))).total_seconds()
            except ValueError:
                age = None
            wait = request.get("wait")
            limit = min(wait, REQUEST_MAX_AGE_SECONDS) if isinstance(wait, (int, float)) else REQUEST_MAX_AGE_SECONDS
            if request.get("command") not in ("rebalance", "liquidate", "settle", "plan") or age is None or not 0 <= age <= limit:
                self.runtime.ledger.log(
                    "request", "A command-line request was ignored: it was unreadable, too old or dated in the future",
                    ts=now.isoformat(),
                )
                if age is not None and limit < age <= limit + 5:  # 2.14.0: the asker may still be looking; an older one has gone
                    late = {"ok": False, "results": [], "message": "Meowth was busy and saw the request too late, so nothing was done. "
                            "Ask again in a minute."}
                    try:
                        atomic_write_text(folder / f"{path.stem}.result.json", json.dumps(late))
                    except OSError as exc:
                        log.warning("The answer to a late request could not be written: %s", exc)
                continue
            symbol = request.get("symbol") if isinstance(request.get("symbol"), str) else None
            details = request.get("details") if isinstance(request.get("details"), dict) else {}
            self.runtime.ledger.log(
                "request", f"Command line asked for: {request['command']}" + (f" {symbol}" if symbol else ""),
                ts=now.isoformat(),
            )
            try:
                answer = carry_out(self.runtime, request["command"], symbol, now, **details)
            except Exception as exc:
                log.exception("An owner command failed")
                answer = {"ok": False, "results": [], "message": f"{type(exc).__name__}: {exc}"}
            if request["command"] != "plan":  # 1.9.9: a plan preview changes nothing the loop looks at
                self._attempt_at = None  # the owner acted: the month is looked at again right away
            target = folder / f"{path.stem}.result.json"  # named after the request file itself, nothing inside it
            atomic_write_text(target, json.dumps(answer, default=str))  # 2.2.0: never seen half written

    def daily(self, now: datetime) -> None:
        """Once per UTC day: one snapshot for the charts and one backup of the ledger."""
        day = now.date().isoformat()
        engine, paths = self.runtime.engine, self.runtime.paths
        if self._backup_day != day:
            suffix = "_live" if self.runtime.books == "live" else ""
            target = paths.backups / f"ledger{suffix}-{day}.db"
            if not target.exists():
                self.runtime.ledger.backup(target)
                for old in sorted(paths.backups.glob(f"ledger{suffix}-????-??-??.db"))[:-BACKUPS_KEPT]:
                    try:
                        old.unlink()
                    except OSError as exc:
                        log.warning("Old backup %s could not be removed: %s", old.name, exc)
            self._backup_day = day
        if self._snapshot_day == day:
            return
        mono = time.monotonic()
        if self._snapshot_try is not None and mono - self._snapshot_try < SNAPSHOT_RETRY_SECONDS:
            return
        self._snapshot_try = mono
        try:
            wrote = engine.write_snapshot(now.isoformat())
        except Exception as exc:  # no price right now: tried again later the same day
            log.warning("Today's chart point is not written yet: %s", exc)
            return
        self._snapshot_day = day
        self._snapshot_try = None
        if wrote:
            append_metric(paths, "snapshot", day=day, mode=self.runtime.mode)

    def fleet_metrics(self, now: datetime) -> None:
        """One equity_usd fleet metric line per UTC day (the file is read once per day to find today's)."""
        moment = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
        day = moment.astimezone(timezone.utc).date().isoformat()
        if self._equity_day == day:
            return
        mono = time.monotonic()
        if self._equity_try is not None and mono - self._equity_try < EQUITY_RETRY_SECONDS:
            return
        self._equity_try = mono
        paths = self.runtime.paths
        if not fleet_metric_on_day(paths, "equity_usd", day):
            equity = self.runtime.engine.status()["equity_usd"]
            if not _fleet_metric_line(paths, "equity_usd", round(float(equity), 2), moment):
                return  # not written: tried again in a minute
        self._equity_day = day
        self._equity_try = None

    def review(self, now: datetime) -> None:
        """Measured feedback: when Meowth trails its benchmark, write a proposal file. Nothing is changed."""
        try:
            proposals.review_against_benchmark(
                self.runtime.paths.proposals, self.runtime.ledger, self.runtime.cfg, month=scheduler.month_key(now)
            )
        except Exception as exc:
            log.warning("Monthly review failed: %s", exc)

    # ------------------------------------------------------------------ one tick

    def stop_upkeep(self) -> None:
        """While Stop is on, approvals for buys given before it are void (Resume does not revive them)."""
        if self.runtime.engine.stopped() and not self._dry():
            self.runtime.engine.void_approvals("Stop was pressed after it was given", side="buy")

    def tick(self) -> None:
        now = self.clock()
        steps: tuple[tuple[str, Callable[[], Any]], ...] = (
            ("stop upkeep", self.stop_upkeep),
            ("fleet metrics", lambda: self.fleet_metrics(now)),
            ("connection upkeep", self.connection_upkeep),
            ("sign-in reminder", lambda: self.login.check(now) if self.login is not None else None),
            ("live upkeep", self.live_upkeep),
            ("first real order check", self.runtime.engine.check_live_proof),
            ("owner liquidations", lambda: self.liquidation_upkeep(now)),
            ("command-line requests", lambda: self.requests(now)),
            ("last month's notice", lambda: self.month_end_notice(now)),
            ("monthly rebalance", lambda: self.monthly(now)),
            ("daily snapshot and backup", lambda: self.daily(now)),
            ("partner desk and talk", lambda: self.partner.tick() if self.partner is not None else None),
        )
        for name, step in steps:
            try:
                step()
            except Exception:  # one failing step must not stop the others or the process
                log.exception("Step failed: %s", name)
        self.last_tick_done = time.monotonic()


def _setting_id(name: str, env_file: dict[str, str]) -> int | None:
    value = setting(name, env_file)
    return int(value) if value is not None and value.isdigit() else None


class MeteredModel:
    """FleetBrain's model callable: chat.generate(system, messages), then (returned or raised) the estimate
    of tries that may have been billed without usage (chat.pop_unrecorded_estimate()) is added to the
    meter with add_cost(), so timed-out or failed tries cannot spend past the cap unseen. FleetBrain
    still records the call itself (record(input, output), or record(0, 0) after an exception)."""

    def __init__(self, chat: Any, meter: Any) -> None:
        self.chat = chat
        self.meter = meter

    def __repr__(self) -> str:
        return f"MeteredModel({self.chat!r})"

    def __call__(self, system: str, messages: list[dict]) -> Any:
        try:
            return self.chat.generate(system, messages)
        finally:
            self._add_estimate()

    def _add_estimate(self) -> None:
        try:
            input_tokens, output_tokens = self.chat.pop_unrecorded_estimate()
            if input_tokens or output_tokens:
                cost = self.meter.add_cost(input_tokens, output_tokens)
                log.info("Chat tries that may have been billed without an answer were counted: about %.4f USD",
                         cost)
        except Exception as exc:  # never hide the model's own result or error
            log.warning("The estimate of unanswered chat tries could not be counted: %s", type(exc).__name__)


def news_text(home: str) -> str:
    """1.10.1: the read-only `!news` answer (it only reads data/news/news.json)."""
    from .news_side import text_for_command

    return text_for_command(home)


def build_fleet(runtime: Runtime, env_file: dict[str, str]) -> Any:
    """Meowth's chat parts: the spending meter, the model (only with ANTHROPIC_API_KEY), the shared roundtable
    and FleetBrain. None when MEOWTH_OWNER_USER_ID or MEOWTH_DISCORD_CHANNEL_ID is missing (no Discord chat)."""
    from . import roundtable
    from .commands import CommandHandler
    from .fleet import FleetBrain
    from .llm import AnthropicChat, UsageMeter, chat_effort_for

    owner = _setting_id("MEOWTH_OWNER_USER_ID", env_file)
    channel = _setting_id("MEOWTH_DISCORD_CHANNEL_ID", env_file)
    if owner is None or channel is None:
        return None
    cfg, paths = runtime.cfg, runtime.paths
    agents = _setting_id("AGENTS_CHANNEL_ID", env_file)
    peers = roundtable.parse_peers(setting("AGENT_PEERS", env_file) or "")
    meter = UsageMeter(paths.chat_usage, cfg.chat_monthly_cap_usd, cfg.chat_price_in_per_mtok,
                       cfg.chat_price_out_per_mtok, cfg.chat_max_calls_per_day)
    # 1.3.0: every chat cost also counts against the daily budget shared by the whole fleet.
    from .fleet_budget import FleetBudget
    from .llm import FleetMeter

    # In a rehearsal (DRY_RUN / TRIUMVIRATE_SANDBOX) the shared file is never touched: a private one is used.
    budget_dir = paths.data / "fleet_rehearsal" if external_actions_blocked() else None
    meter = FleetMeter(meter, FleetBudget("Meowth", budget_dir))
    key = setting("ANTHROPIC_API_KEY", env_file)
    model = None
    if key is not None:
        model = MeteredModel(AnthropicChat(key, model=cfg.chat_model, timeout_s=CHAT_TIMEOUT_SECONDS,
                                           max_retries=CHAT_MAX_RETRIES, effort=chat_effort_for(cfg.chat_model)),
                             meter)
    table = None
    if agents is not None and "Meowth" in peers:
        table = roundtable.Roundtable("Meowth", agents, peers, owner, str(paths.roundtable_state))
    if model is None:
        log.info("Chat is off: ANTHROPIC_API_KEY is not set (typed commands and buttons still work)")
    else:
        log.info("Chat is on with %s (effort %s); this month's chat spend so far: %.2f of %.2f USD", cfg.chat_model,
                 chat_effort_for(cfg.chat_model) or "model default", meter.spent_this_month(), meter.monthly_cap_usd)
    if agents is None or table is None:
        log.info("#break_room chat is off: AGENTS_CHANNEL_ID is not set or AGENT_PEERS has no Meowth entry")
    return FleetBrain(
        owner_id=owner, meowth_channel_id=channel, agents_channel_id=agents, roundtable=table,
        my_bot_id=peers.get("Meowth"), claudia_bot_id=_setting_id("CLAUDIA_BOT_USER_ID", env_file),
        model=model, meter=meter, status=runtime.chat_status,
        commands=CommandHandler(runtime.chat_status, runtime.press_stop, runtime.press_resume,
                                halt=runtime.press_halt, unhalt=runtime.press_unhalt,
                                news=lambda: news_text(str(runtime.paths.home))),   # 1.10.1: read-only !news
        state_dir=paths.chat_state, version=__version__,
        metric=lambda name, value: append_fleet_metric(paths, name, value),
    )


def _mark_stopped_on_purpose(paths: Any) -> None:
    """A polite stop (SHUTDOWN file, Ctrl+C, a signal) leaves this note: the watchdog then does not start Meowth."""
    try:
        (paths.data / STOPPED_ON_PURPOSE_FILE).write_text(f"stopped on purpose at {utc_now().isoformat()}\n", encoding="utf-8")
    except OSError as exc:
        log.warning("The stopped-on-purpose note could not be written: %s", exc)


def tick_is_fresh(loop: Any, now: float | None = None, limit: float = TICK_STALL_SECONDS) -> bool:
    """True while the loop finished a tick within `limit` seconds (or has not been built yet: starting up)."""
    if loop is None:
        return True
    moment = time.monotonic() if now is None else now
    return moment - float(getattr(loop, "last_tick_done", moment)) < limit


def _stop_on_signals(stop_event: threading.Event) -> None:
    """Make a polite termination request (SIGTERM, Ctrl+Break) end the loop cleanly."""
    for name in ("SIGTERM", "SIGBREAK"):
        number = getattr(signal, name, None)
        if number is None:
            continue
        try:
            signal.signal(number, lambda *_args: stop_event.set())
        except (ValueError, OSError):  # not the main thread, or not supported here
            pass


def explain_startup_error(exc: BaseException, paths: Any) -> str:
    """A start-up failure in words a non-programmer can act on: which file, and what to do."""
    if isinstance(exc, sqlite3.DatabaseError):
        return (
            f"A data file in {paths.data} cannot be read ({exc}). Move the damaged file out of that folder "
            f"and copy the newest file from {paths.backups} in its place (renamed to the same name), then start Meowth again."
        )
    if isinstance(exc, ValueError):
        return f"{exc}"
    return f"{type(exc).__name__}: {exc}"


def run(
    home: Path,
    dry_run: bool = False,
    port: int | None = None,
    tick_seconds: float = TICK_SECONDS,
    max_ticks: int | None = None,
    serve_dashboard: bool = True,
) -> int:
    """Run Meowth for a home folder until interrupted. Returns the process exit code."""
    paths = ensure_home(home)
    lock = HomeLock(paths.lock)
    if not lock.acquire():
        print(f"Meowth is already running for {paths.home}; not starting a second copy.")
        return EXIT_ALREADY_RUNNING

    stop_event = threading.Event()
    _stop_on_signals(stop_event)
    server = None
    runtime = None
    discord = None
    try:
        beat: dict[str, Any] = {"loop": None, "ledger": None}

        def loop_alive() -> bool:
            return tick_is_fresh(beat["loop"])

        def loop_stalled() -> None:
            if beat["ledger"] is not None:
                beat["ledger"].log(
                    "attention",
                    f"Meowth's main loop has not finished a round for {int(TICK_STALL_SECONDS // 60)} minutes. The "
                    "heartbeat is held back so this shows as not running; restart_meowth.bat starts it fresh",
                    {"stalled": True},
                )

        heartbeat.start(paths.home, __version__, HEARTBEAT_SECONDS, stop_event=stop_event,
                        alive=loop_alive, on_stale=loop_stalled)
        try:
            env_file = load_env_file(paths.home)
            setup_logging(paths, setting("MEOWTH_LOG_LEVEL", env_file))
            log.info("Meowth %s starting for %s", __version__, paths.home)
            write_private(paths.pid, str(os.getpid()))
            shutdown_file = paths.home / SHUTDOWN_FILE
            if shutdown_file.exists():
                shutdown_file.unlink()
            (paths.data / STOPPED_ON_PURPOSE_FILE).unlink(missing_ok=True)
            if paths.requests.is_dir():  # requests left before this start are never carried out
                for leftover in paths.requests.iterdir():
                    try:
                        leftover.unlink()
                    except OSError:
                        pass

            runtime = build_runtime(paths.home, dry_run=dry_run, connect=True)
            runtime.ledger.log(
                "start",
                f"Meowth {__version__} started in {runtime.mode} mode" + (" (dry run)" if runtime.engine.is_dry_run() else ""),
                {"mode": runtime.mode, "dry_run": runtime.engine.is_dry_run()},
            )
            print(f"Meowth {__version__} running in {runtime.mode} mode. Home: {paths.home}")
            if runtime.paused:
                print(f"NOT TRADING: {runtime.engine.trading_paused_reason}")
                runtime.ledger.log("mode", f"Not trading: {runtime.engine.trading_paused_reason}")
            for note in runtime.engine.status()["config_warnings"]:
                print(f"Settings note: {note}")
            print(runtime.history.info()["note"])

            if serve_dashboard:
                wanted, explicit = dashboard_port(env_file, port)
                try:
                    server = bind_server(wanted, allow_fallback=not explicit)
                except OSError as exc:
                    raise ValueError(
                        f"Dashboard port {wanted} on this PC is already in use ({exc}). Close the other program, or "
                        f"set another MEOWTH_DASHBOARD_PORT in {paths.home / '.env'}, then start Meowth again."
                    ) from exc
                token = new_token()
                server.app = DashboardApp(runtime.engine, runtime.ledger, runtime.approvals, token, server.server_port)
                threading.Thread(target=server.serve_forever, name="meowth-dashboard", daemon=True).start()
                write_private(paths.dashboard_token, token)
                atomic_write_json(paths.dashboard_info, {"port": server.server_port, "pid": os.getpid(), "started": utc_now().isoformat()})
                print(f"Dashboard: http://127.0.0.1:{server.server_port}/  (open it with open_dashboard.bat)")

            from .discord_adapter import DiscordAdapter  # optional; never imports discord.py unless enabled

            try:
                fleet = build_fleet(runtime, env_file)
            except Exception as exc:  # chat is optional: approvals and trading go on without it
                log.error("Chat could not be set up (%s); approvals and trading are not affected", type(exc).__name__)
                fleet = None
            discord = DiscordAdapter.from_settings(paths.home, env_file, runtime.approvals, runtime.ledger, fleet=fleet)
            discord.start()
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            message = explain_startup_error(exc, paths)
            log.exception("Meowth could not start: %s", message)
            print(f"Meowth could not start.\n  {message}\n  Details are in {paths.logs / 'meowth.log'}.")
            return EXIT_ERROR

        notify = discord.notify if discord.enabled else None
        runtime.engine.notify = notify
        loop = Loop(runtime, notify=notify)
        try:  # the agents' meeting room (1.7.0 with Zapp, 1.9.3 all agents); optional, trading goes on without it
            from . import partner_side

            loop.partner = partner_side.build(runtime, fleet, notify,
                                              room_post=discord.room_notify if discord.enabled else None)
            if loop.partner is not None:
                loop.partner.refresh()
                log.info("Meeting room: on (freedom: %s; shared folder %s)", loop.partner.settings()["autonomy"], loop.partner.folder)
        except Exception as exc:
            log.warning("The meeting room could not be set up (%s); trading is not affected", type(exc).__name__)
        try:  # 1.9.7: a reminder a day before the Robinhood sign-in runs out; optional, trading goes on without it
            from . import login_watch

            loop.login = login_watch.build(runtime, loop._tell, lambda text: loop._notice("sign-in", text))
        except Exception as exc:
            log.warning("The sign-in reminder could not be set up (%s); trading is not affected", type(exc).__name__)
        news = None
        try:  # 1.10.0: read-only market news in its own thread; optional, trading goes on without it
            from .news_side import NewsSide

            news = NewsSide(runtime, fleet, notify)
            news.update_symbols()
            news.start()
            log.info("News: on (every 30 min, read-only)")
        except Exception as exc:
            log.warning("News could not be set up (%s); trading is not affected", type(exc).__name__)
        beat["loop"], beat["ledger"] = loop, runtime.ledger
        ticks = 0
        while not stop_event.is_set():
            runtime.phone_approvals = discord.state
            loop.tick()
            if news is not None:
                try:
                    news.update_symbols()
                except Exception:  # never lets news trouble the loop
                    pass
            ticks += 1
            if max_ticks is not None and ticks >= max_ticks:
                break
            deadline = time.monotonic() + tick_seconds
            while time.monotonic() < deadline and not stop_event.is_set():
                if shutdown_file.exists():
                    log.info("SHUTDOWN file found; stopping")
                    stop_event.set()
                    break
                time.sleep(min(0.2, tick_seconds))
        _mark_stopped_on_purpose(paths)
        return EXIT_OK
    except KeyboardInterrupt:
        log.info("Interrupted; stopping")
        _mark_stopped_on_purpose(paths)
        return EXIT_OK
    finally:
        stop_event.set()
        if discord is not None:
            discord.stop()
        if server is not None:
            server.shutdown()
            server.server_close()
        for leftover in (paths.dashboard_info, paths.dashboard_token, paths.home / SHUTDOWN_FILE):
            try:
                leftover.unlink(missing_ok=True)
            except OSError:
                pass
        if runtime is not None:
            runtime.close()
        lock.release()
        try:  # last: restart_meowth.bat starts the next copy when this file is gone, and the lock is free by then
            paths.pid.unlink(missing_ok=True)
        except OSError:
            pass
