"""Wires the parts together for one home folder: paths, logging, config, ledger, broker, engine.

Practice money and real money never share a ledger: practice uses data/ledger.db, live uses
data/ledger_live.db (each with its own approvals file). Which pair is opened is decided once,
at start-up; going live therefore always needs a restart.

A home whose config says live never trades the practice book. Live trading needs, all at once:
config mode "live", the LIVE_OK file, a `doctor --broker` run that passed for this version, a
working broker connection, and an account Robinhood marks as allowed for agents. If any of these
is missing nothing is traded at all, and the reason is shown.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import math
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import __version__, adopted, scheduler
from .approvals import ApprovalStore
from .broker import MarketData, PaperBroker, RobinhoodBroker
from .config import Config, ensure_config, load_config, unreachable_settings
from .data import PriceBook, PriceError
from .engine import BENCHMARK_SYMBOL, LIVE_OK_FILE, Engine, live_gate
from .ledger import Ledger
from .util import (
    REPLACE_RETRIES,
    REPLACE_RETRY_SECONDS,
    external_actions_blocked,
    load_env_file,
    parse_ts,
    read_bytes_with_retry,
    read_json,
    setting,
    utc_now,
    utc_now_iso,
)

log = logging.getLogger(__name__)

PRACTICE_DEPOSIT_ID = "practice-initial-deposit"
DEFAULT_DASHBOARD_PORT = 8787
QUOTE_MAX_AGE_SECONDS = 60.0
HISTORY_MONTHS = 16  # months of bars asked for; the signal needs 13 closes
HISTORY_MIN_GAP_SECONDS = 600.0  # at most one history request every 10 minutes ...
HISTORY_MAX_PER_DAY = 12  # ... and at most 12 a day
PLAN_KEEP_TRIES = 6  # 1.9.9: a plan preview never uses the last 6 of them (they are kept for real rebalances)
OPTIONAL_MISSING_MAX_SHARE = 0.15  # 1.9.0: more companies than this without usable history = no rebalance
_THIRD_PARTY_LOGGERS = ("mcp", "httpx", "httpx2", "httpcore", "httpcore2", "anyio", "asyncio", "discord", "urllib3")


@dataclass(frozen=True)
class HomePaths:
    home: Path

    @property
    def config(self) -> Path:
        return self.home / "config.toml"

    @property
    def data(self) -> Path:
        return self.home / "data"

    @property
    def logs(self) -> Path:
        return self.home / "logs"

    @property
    def proposals(self) -> Path:
        return self.home / "proposals"

    @property
    def backups(self) -> Path:
        return self.home / "backups"

    @property
    def health(self) -> Path:
        return self.home / "health.json"

    @property
    def stop(self) -> Path:
        return self.home / "STOP"

    @property
    def live_ok(self) -> Path:
        return self.home / LIVE_OK_FILE

    @property
    def lock(self) -> Path:
        return self.data / "meowth.lock"

    @property
    def pid(self) -> Path:
        return self.data / "meowth.pid"

    @property
    def dashboard_info(self) -> Path:
        return self.data / "dashboard.json"

    @property
    def dashboard_token(self) -> Path:
        return self.data / "dashboard.token"

    @property
    def doctor_marker(self) -> Path:
        return self.data / "doctor_ok.json"

    @property
    def requests(self) -> Path:
        return self.data / "requests"

    @property
    def metrics(self) -> Path:
        return self.logs / "metrics.jsonl"

    @property
    def fleet_metrics(self) -> Path:
        """ts/metric/value lines for Claudia's measurements (equity_usd, rebalance_runtime_s, chat_reply_seconds)."""
        return self.logs / "fleet_metrics.jsonl"

    @property
    def chat_usage(self) -> Path:
        """The chat spending meter (UsageMeter)."""
        return self.data / "chat_usage.json"

    @property
    def chat_state(self) -> Path:
        """FleetBrain's state folder (#meowth turns, chat-paused day, certification ids)."""
        return self.data / "chat"

    @property
    def roundtable_state(self) -> Path:
        """The shared roundtable's state folder (its day counters and the channel log)."""
        return self.data / "roundtable"

    @property
    def discord_intents(self) -> Path:
        """Written when Discord refuses the Message Content Intent, so `doctor` can say so."""
        return self.data / "discord_intents.json"

    def ledger(self, mode: str) -> Path:
        return self.data / ("ledger_live.db" if mode == "live" else "ledger.db")

    def approvals(self, mode: str) -> Path:
        return self.data / ("approvals_live.db" if mode == "live" else "approvals.db")


def ensure_home(home: Path) -> HomePaths:
    """Create the home folder layout and a first config.toml with safe defaults."""
    paths = HomePaths(Path(home).resolve())
    for folder in (paths.home, paths.data, paths.logs, paths.proposals):
        folder.mkdir(parents=True, exist_ok=True)
    if ensure_config(paths.config):
        log.info("Created %s with safe defaults (practice mode)", paths.config)
    return paths


def setup_logging(paths: HomePaths, level: str | None = None, console: bool = True, filename: str = "meowth.log") -> None:
    """Log to logs/<filename> (rotating, UTF-8) and optionally to the console.

    The running process and the one-off commands use different files, so two processes never
    rotate the same file. A DEBUG level applies to Meowth's own loggers only: third-party
    libraries stay at INFO or quieter, so their debug output (which may contain request details)
    is never written. No secrets are logged.
    """
    root = logging.getLogger()
    wanted = getattr(logging, str(level or "INFO").upper(), logging.INFO)
    wanted = wanted if isinstance(wanted, int) else logging.INFO
    root.setLevel(max(wanted, logging.INFO))
    logging.getLogger("meowth").setLevel(wanted)
    for name in _THIRD_PARTY_LOGGERS:
        logging.getLogger(name).setLevel(max(wanted, logging.WARNING))
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    for handler in list(root.handlers):
        if getattr(handler, "_meowth", False):
            root.removeHandler(handler)
            handler.close()
    try:
        paths.logs.mkdir(parents=True, exist_ok=True)
        file_handler: logging.Handler = logging.handlers.RotatingFileHandler(
            str(paths.logs / filename), maxBytes=2_000_000, backupCount=5, encoding="utf-8", delay=True
        )
        file_handler.setFormatter(formatter)
        file_handler._meowth = True  # type: ignore[attr-defined]
        root.addHandler(file_handler)
    except OSError as exc:  # logging must never stop the agent
        print(f"warning: cannot write the log file: {exc}")
    if console:
        stream = logging.StreamHandler()
        stream.setFormatter(_ConsoleFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        stream.setLevel(logging.WARNING)
        stream._meowth = True  # type: ignore[attr-defined]
        root.addHandler(stream)


class _ConsoleFormatter(logging.Formatter):
    """Console lines without Python tracebacks; the full traceback goes to the log file only."""

    def format(self, record: logging.LogRecord) -> str:
        saved = record.exc_info, record.exc_text, record.stack_info
        record.exc_info = record.exc_text = record.stack_info = None
        try:
            return super().format(record)
        finally:
            record.exc_info, record.exc_text, record.stack_info = saved


def append_metric(paths: HomePaths, event: str, **fields: Any) -> None:
    """Append one JSON line to logs/metrics.jsonl (numbers and short labels only)."""
    line = json.dumps({"ts": utc_now_iso(), "event": event, "version": __version__, **fields}, default=str)
    try:
        paths.logs.mkdir(parents=True, exist_ok=True)
        with paths.metrics.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(line + "\n")
    except OSError as exc:
        log.warning("Could not write metrics: %s", exc)


_FLEET_METRIC_LOCK = threading.Lock()


def _fleet_metric_line(paths: HomePaths, metric: str, value: float, now: datetime | None = None) -> bool:
    """Append one {"ts","metric","value"} line; True when it was written. Never raises."""
    if not isinstance(metric, str) or not metric.strip():
        return False
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return False
    moment = now if now is not None else utc_now()
    moment = moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)
    line = json.dumps({"ts": moment.isoformat(), "metric": metric, "value": value}) + "\n"
    for attempt in range(REPLACE_RETRIES + 1):
        try:
            with _FLEET_METRIC_LOCK:
                paths.logs.mkdir(parents=True, exist_ok=True)
                with paths.fleet_metrics.open("a", encoding="utf-8", newline="\n") as handle:
                    handle.write(line)  # one complete line per write
            return True
        except PermissionError:
            if attempt >= REPLACE_RETRIES:
                log.warning("Could not write the fleet metric %s: the file is locked", metric)
                return False
            time.sleep(REPLACE_RETRY_SECONDS)
        except OSError as exc:
            log.warning("Could not write the fleet metric %s: %s", metric, type(exc).__name__)
            return False
    return False  # pragma: no cover - the loop always returns


def append_fleet_metric(paths: HomePaths, metric: str, value: float, now: datetime | None = None) -> None:
    """Append one JSON line with exactly ts (ISO-8601 UTC), metric and value to logs/fleet_metrics.jsonl.

    A non-finite or bool value, or an empty metric name, writes nothing. Never raises for a file error.
    """
    _fleet_metric_line(paths, metric, value, now)


def fleet_metric_on_day(paths: HomePaths, metric: str, day: str) -> bool:
    """True when logs/fleet_metrics.jsonl already has a `metric` line on the UTC day `day` (YYYY-MM-DD).

    Bytes that are not UTF-8 (a file re-saved as UTF-16, a torn write) only make those lines unusable:
    every line that still reads as one JSON object counts, so a damaged file never stops the metric.
    """
    try:
        text = read_bytes_with_retry(paths.fleet_metrics).decode("utf-8", errors="replace")
    except FileNotFoundError:
        return False
    except OSError as exc:
        log.warning("Could not read the fleet metrics: %s", type(exc).__name__)
        return True  # unknown: better no line than a second one
    for raw in text.splitlines():
        try:
            row = json.loads(raw.strip("\x00﻿� \t"))
            if isinstance(row, dict) and row.get("metric") == metric and parse_ts(row.get("ts")).date().isoformat() == day:
                return True
        except (ValueError, TypeError, AttributeError, RecursionError):
            continue
    return False


def restrict_to_owner(path: Path) -> None:
    """Make a file readable by the current user only, as far as the operating system allows."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    user = os.environ.get("USERNAME")
    if os.name == "nt" and user:
        try:  # Windows ignores chmod: drop inherited permissions and grant the current user only
            subprocess.run(
                ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:F"],
                capture_output=True, timeout=10, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass


def write_private(path: Path, text: str) -> None:
    """Write a small file readable by the owner only (where the platform supports it)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    restrict_to_owner(path)


def previous_month(moment: datetime) -> str:
    return f"{moment.year - (moment.month == 1)}-{(moment.month - 2) % 12 + 1:02d}"


def _month_label(month: str) -> str:
    names = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
             "November", "December")
    return f"{names[int(month[5:7]) - 1]} {month[:4]}"


class QuoteSource:
    """quote(symbol) for the engine: fresh broker quotes when connected, else the price book.

    With `require_fresh` (live trading) a quote that cannot be refreshed raises PriceError, so no
    order is ever sized from a stale price.
    """

    def __init__(
        self,
        pricebook: PriceBook,
        reader: Any = None,
        symbols: tuple[str, ...] = (),
        require_fresh: bool = False,
        max_age: float = QUOTE_MAX_AGE_SECONDS,
    ) -> None:
        self.pricebook = pricebook
        self.reader = reader
        self.symbols = tuple(dict.fromkeys(symbols))
        self.require_fresh = require_fresh
        self.max_age = max_age
        self._prices: dict[str, float] = {}
        self._read_at: float | None = None
        self._failed_at: float | None = None
        self._symbol_at: dict[str, float] = {}  # when each fund's price was last read from the broker
        self._missed_at: dict[str, float] = {}  # when the broker last left a fund out of its answer

    def _fresh(self, symbol: str, now: float) -> bool:
        """True when this fund's own price came from the broker within the allowed age.

        A fund the broker leaves out of an answer (halted, not trading) keeps its old price in
        `_prices`; without a read time of its own that old price would pass as fresh.
        """
        read_at = self._symbol_at.get(symbol)
        return read_at is not None and now - read_at <= self.max_age and symbol in self._prices

    def refresh(self, extra: tuple[str, ...] = ()) -> bool:
        """Read all symbols from the broker now. False when there is no connection or it failed."""
        if self.reader is None:
            return False
        # 1.9.0: a symbol asked for by name (a company held or about to be bought) stays on the standing list,
        # so the wide stock list itself is never quoted as a whole.
        self.symbols = tuple(dict.fromkeys(self.symbols + tuple(extra)))
        wanted = list(self.symbols)
        try:
            prices = self.reader.quotes(wanted)
        except Exception as exc:
            self._failed_at = time.monotonic()
            log.warning("Quotes could not be read from the broker: %s: %s", type(exc).__name__, exc)
            return False
        if not prices:
            self._failed_at = time.monotonic()
            log.warning("The broker returned no usable quotes")
            return False
        now = time.monotonic()
        self._prices.update(prices)
        for symbol in prices:  # from 1.3.0: each fund carries its own read time
            self._symbol_at[symbol] = now
        self._read_at = now
        try:
            self.pricebook.save_quotes(prices)
        except (OSError, PriceError) as exc:
            log.warning("Quotes could not be cached: %s", exc)
        return True

    def live_quotes(self) -> bool:
        """True when the latest quotes came from the broker within the allowed age."""
        return self._read_at is not None and time.monotonic() - self._read_at <= self.max_age

    def __call__(self, symbol: str) -> float:
        if self.reader is not None:
            now = time.monotonic()
            recently_failed = self._failed_at is not None and now - self._failed_at < 30.0
            recently_missed = now - self._missed_at.get(symbol, float("-inf")) < 30.0
            if not self._fresh(symbol, now) and not recently_failed and not recently_missed:
                self.refresh((symbol,))
                now = time.monotonic()
                if not self._fresh(symbol, now):
                    self._missed_at[symbol] = now  # do not ask the broker again on every call
            if self._fresh(symbol, now):
                return self._prices[symbol]
            if self.require_fresh:
                raise PriceError(f"no fresh quote for {symbol} from the broker")
        return self.pricebook.quote(symbol)


class HistorySource:
    """Month-end closes for the signal, and an honest description of where they come from.

    With a broker connection every month the signal needs comes from get_equity_historicals in
    one consistent, split-adjusted basis (not adjusted for dividends). Without one, the bundled
    file is used: frozen sample prices in practice mode, and in live mode only while it still
    reaches last month. Broker requests are bounded: at most one every 10 minutes and 12 a day.

    The history must be whole: if any fund on the allow-list lacks a gap-free run of the 13
    months the signal needs, closes() raises and there is no rebalance at all (a fund is never
    sold because its data is missing). The source is fixed for a month once the first order of
    that month has been requested (pin()), and is not switched before the next month.
    """

    def __init__(
        self,
        pricebook: PriceBook,
        reader: Any,
        symbols: tuple[str, ...],
        live: bool,
        clock: Callable[[], datetime] = utc_now,
        ledger: Ledger | None = None,
        optional: tuple[str, ...] = (),
        min_optional_price: float = 0.0,
        optional_funds: tuple[str, ...] = (),
    ) -> None:
        self.pricebook = pricebook
        self.reader = reader
        self.symbols = tuple(symbols)
        # 1.9.0: single companies. One of them with incomplete months or a last close under the floor is
        # left out of this month's table; a fund (anything not in `optional`) still stops the rebalance.
        self.optional = frozenset(optional)
        # 1.9.1: funds that may be too new for 13 months of history: left out like a company, no price floor.
        self.optional_funds = frozenset(optional_funds)
        self.min_optional_price = float(min_optional_price)
        self.left_out: tuple[str, ...] = ()
        self.young_funds: tuple[str, ...] = ()
        self.short_funds: tuple[str, ...] = ()
        self.live = live
        self.clock = clock
        self.ledger = ledger
        self._table: tuple[str, dict[str, list[float]]] | None = None  # (through month, closes)
        self._incomplete: tuple[str, str] | None = None  # (through month, what is missing)
        self._last_try: float | None = None
        self._tries: tuple[str, int] = ("", 0)  # ("<UTC date>/window" or "<UTC date>/outside", tries)
        self._bucket: str | None = None  # 1.9.6: "window" or "outside" at the last _may_ask
        self._told_unposted: str | None = None  # 1.9.6: the month whose "not posted yet" line was logged
        self._problem = ""
        self._used: tuple[str, str] | None = None  # (month, source) of the last closes() that succeeded
        self._pins: dict[str, str] = {}
        self.requests_made = 0

    def _may_ask(self, now: datetime) -> bool:
        """May Robinhood's history be asked now? At most one request every 10 minutes and 12 a day.

        1.9.6: the 12 a day are counted apart for inside and outside the trading window (10:00-15:30
        New York time). Tries made overnight or after hours can never use up the window's tries, and
        the first look after the window opens asks at once (no 10-minute wait) and forgets an
        "incomplete" answer kept from before the window. On 2026-12-01 Robinhood had not posted
        November's bars at midnight New York time; the overnight tries used up the day's 12 and the
        stale answer was kept through the whole window.
        """
        mono = time.monotonic()
        bucket = "window" if scheduler.in_rebalance_window(now) else "outside"
        key = f"{now.date().isoformat()}/{bucket}"
        count = self._tries[1] if self._tries[0] == key else 0
        window_opened = bucket == "window" and self._bucket == "outside"
        self._bucket = bucket
        if count >= HISTORY_MAX_PER_DAY:
            return False
        if not window_opened and self._last_try is not None and mono - self._last_try < HISTORY_MIN_GAP_SECONDS:
            return False
        if window_opened:
            self._incomplete = None  # asked fresh now; set again only if the fresh answer still has a gap
        self._last_try = mono
        self._tries = (key, count + 1)
        return True

    def may_read_for_plan(self, now: datetime) -> bool:
        """1.9.9: may a plan preview use the price history now without risking a real rebalance's requests?

        True when last month's table is already loaded (a preview then asks Robinhood for nothing), when this
        month's prices come from the bundled file, or when at least PLAN_KEEP_TRIES of today's requests for the
        present half of the day (trading window / outside it) are still unused. Otherwise the preview is refused,
        so pressing 'Plan' can never use up the requests a real rebalance needs.
        """
        if self._table is not None and self._table[0] == previous_month(now):
            return True
        if self.reader is None or self.pinned(now.strftime("%Y-%m")) == "bundled":
            return True
        bucket = "window" if scheduler.in_rebalance_window(now) else "outside"
        key = f"{now.date().isoformat()}/{bucket}"
        used = self._tries[1] if self._tries[0] == key else 0
        return HISTORY_MAX_PER_DAY - used > PLAN_KEEP_TRIES

    def pinned(self, month: str) -> str | None:
        """The price source fixed for `month` ('broker' or 'bundled'), or None when none is fixed yet."""
        if month not in self._pins and self.ledger is not None:
            for entry in self.ledger.activity(limit=50, kind="prices"):
                if entry["data"].get("month") == month and entry["data"].get("source") in ("broker", "bundled"):
                    self._pins[month] = entry["data"]["source"]
                    break
        return self._pins.get(month)

    def pin(self) -> None:
        """Fix this month's source to the one the last successful closes() used (once per month)."""
        if self._used is None or self.pinned(self._used[0]) is not None:
            return
        month, source = self._used
        self._pins[month] = source
        if self.ledger is not None:  # written down, so a restart keeps the same source
            words = "Robinhood's monthly closes" if source == "broker" else "the bundled price file"
            self.ledger.log(
                "prices", f"Signal prices for {month} come from {words}; this is not changed before next month",
                {"month": month, "source": source},
            )

    def _from_broker(self, now: datetime) -> dict[str, list[float]] | None:
        """The whole broker history, None when it cannot be read; PriceError when it has a gap."""
        through = previous_month(now)
        if self._table is not None and self._table[0] == through:
            return self._table[1]
        if not self._may_ask(now):
            if self._incomplete is not None and self._incomplete[0] == through:
                raise PriceError(self._incomplete[1])
            return None
        year, month = now.year, now.month - HISTORY_MONTHS
        while month <= 0:
            year, month = year - 1, month + 12
        self.requests_made += 1
        try:
            bars = self.reader.monthly_closes(list(self.symbols), f"{year:04d}-{month:02d}-01T00:00:00Z")
        except Exception as exc:
            self._problem = f"Robinhood's price history could not be read ({type(exc).__name__})"
            log.warning("%s: %s", self._problem, exc)
            return None
        needed = [through]
        while len(needed) < 13:
            year, month = int(needed[0][:4]), int(needed[0][5:7]) - 1
            needed.insert(0, f"{year - (month == 0)}-{month or 12:02d}")
        closes: dict[str, list[float]] = {}
        left_out: list[str] = []
        young: list[str] = []
        short: list[str] = []
        for symbol in self.symbols:
            series = dict(bars.get(symbol, []))
            missing = [label for label in needed if label not in series]
            if symbol in self.optional_funds and missing:
                # 1.9.2: a young fund is judged on the months it has: the unbroken run that ends last month.
                run: list[float] = []
                for label in reversed(needed):
                    if label not in series:
                        break
                    run.insert(0, series[label])
                if len(run) >= 2:
                    closes[symbol] = run
                    short.append(symbol)
                else:
                    young.append(symbol)  # under two month-end closes: nothing to judge it on yet
                continue
            if symbol in self.optional and (missing or series[needed[-1]] < self.min_optional_price):
                left_out.append(symbol)
                continue
            if missing:
                self._problem = (
                    f"no rebalance: Robinhood's price history for {symbol} is not complete "
                    f"({_month_label(missing[-1])} is missing)"
                )
                self._incomplete = (through, self._problem)
                if missing[-1] == through and self._told_unposted != through:
                    self._told_unposted = through
                    log.warning(
                        "Robinhood has not posted %s's prices yet; Meowth will ask again, and asks fresh "
                        "when the trading window opens", _month_label(through),
                    )
                raise PriceError(self._problem)
            closes[symbol] = [series[label] for label in needed]
        if len(left_out) > OPTIONAL_MISSING_MAX_SHARE * max(len(self.optional), 1) and len(left_out) > 5:
            # So many companies without usable history is a data problem, not a few new listings.
            self._problem = (
                f"no rebalance: Robinhood's price history is missing or below the price floor for "
                f"{len(left_out)} of {len(self.optional)} companies"
            )
            self._incomplete = (through, self._problem)
            raise PriceError(self._problem)
        self.left_out = tuple(left_out)
        self.young_funds = tuple(young)
        self.short_funds = tuple(short)
        if short:
            log.info("Judged on a short history (under 13 months): %s", ", ".join(short))
        if young:
            log.info("Too new to judge (under 2 month-end closes), held as they are: %s", ", ".join(young))
        if left_out:
            log.info("Left out of this month's ranking (short history or under the price floor): %d companies", len(left_out))
        self._problem, self._incomplete = "", None
        self._table = (through, closes)
        return closes

    def closes(self) -> dict[str, list[float]]:
        """Closes per symbol, oldest first, from one source. Raises PriceError when there is none to use."""
        now = self.clock()
        month = now.strftime("%Y-%m")
        pinned = self.pinned(month)
        if self.reader is not None and pinned != "bundled":
            table = self._from_broker(now)
            if table is not None:
                self._used = (month, "broker")
                return table
        if pinned == "broker":
            raise PriceError(
                "this month's signal prices come from Robinhood and cannot be read right now"
                + (f" ({self._problem})" if self._problem else "")
            )
        bundled = self.pricebook.month_end_closes(self.symbols)
        for symbol in self.symbols:
            series = bundled.get(symbol, [])
            if len(series) < 13 or any(not math.isfinite(value) for value in series[-13:]):
                raise PriceError(f"no rebalance: the bundled price file has no complete history for {symbol}")
        if self.live and self.pricebook.last_month() < previous_month(now):
            raise PriceError(
                "month-end price history is not up to date"
                + (f" ({self._problem})" if self._problem else "")
                + "; no order is placed until it is"
            )
        self._used = (month, "bundled")
        return bundled

    def info(self) -> dict:
        """What the page should say about the prices in use."""
        now = self.clock()
        through = previous_month(now)
        if self.reader is not None and self._table is not None and self._table[0] == through:
            note = (
                f"Signal prices: Robinhood monthly closes through {_month_label(through)} "
                "(adjusted for splits, not for dividends)."
            )
            return {"source": "broker", "last_month": through, "stale": False, "note": note}
        last = self.pricebook.last_month()
        stale = last < through
        if self.reader is not None and self._incomplete is not None and self._incomplete[0] == through:
            note = "Warning: " + self._incomplete[1] + ". Nothing is traded until the history is whole."
            return {"source": "broker", "last_month": through, "stale": False, "note": note}
        if self.pinned(now.strftime("%Y-%m")) == "bundled" and (self.live or self.reader is not None):
            note = f"Signal prices this month: the bundled price file (last month {_month_label(last)}), fixed for the month."
        elif self.live or self.reader is not None:
            note = (
                f"Warning: signal prices come from the bundled file (last month {_month_label(last)}) because "
                + (self._problem or "Robinhood's price history has not been read yet") + "."
            )
        else:
            note = f"Practice prices: bundled sample, last updated {_month_label(last)}. Not live."
            if stale:
                note += (
                    " This history is older than last month, so practice results will not change. Real prices "
                    "need the read-only Robinhood connection (see README, \"Practice with real prices\")."
                )
        return {"source": "bundled", "last_month": last, "stale": stale, "note": note}


def _consecutive(labels: list[str]) -> bool:
    for earlier, later in zip(labels, labels[1:]):
        year, month = int(earlier[:4]), int(earlier[5:7])
        if later != f"{year + (month == 12)}-{month % 12 + 1:02d}":
            return False
    return True


class _NoBroker:
    """Stands in where no order may be sent at all."""

    is_live = False

    def submit(self, *_args: Any, **_kwargs: Any) -> dict:
        raise RuntimeError("no broker: trading is paused")


@dataclass
class Runtime:
    """Everything one command or the long-running loop needs for a home folder."""

    paths: HomePaths
    cfg: Config
    mode: str  # "live" only when real orders can be sent; otherwise "practice"
    mode_reason: str
    books: str  # which ledger is open: "live" or "practice"
    ledger: Ledger
    approvals: ApprovalStore
    pricebook: PriceBook
    quote: QuoteSource
    history: HistorySource
    engine: Engine
    live_broker: RobinhoodBroker | None = None
    env_file: dict[str, str] = field(default_factory=dict, repr=False)
    connection: Any = None
    notices: list[str] = field(default_factory=list)
    phone_approvals: str = "off"

    @property
    def paused(self) -> bool:
        """True when the config asks for live trading but it is not active: nothing is traded."""
        return self.cfg.mode == "live" and self.mode != "live"

    def close(self) -> None:
        if self.connection is not None:
            try:
                self.connection.close()
            except Exception as exc:  # pragma: no cover - shutdown best effort
                log.warning("Closing the broker connection failed: %s", exc)
        self.ledger.close()
        self.approvals.close()

    def rebalance(self, now: str | None = None) -> list[dict]:
        """engine.rebalance, then fix this month's price source once an order has been requested."""
        results = self.engine.rebalance(now)
        requested = ("pending_approval", "submitted", "filled", "uncertain", "sent", "closed")
        pin = getattr(self.history, "pin", None)  # a history with one source only has nothing to fix
        if callable(pin) and not self.engine.is_dry_run() and any(item["status"] in requested for item in results):
            pin()
        return results

    # ------------------------------------------------------------------ chat (1.1.0)

    def chat_status(self) -> dict:
        """The STATUS dict that chat uses (CommandHandler and FleetBrain): the dashboard's numbers, plainly.

        Reads only. Keys: mode, live_paused, trading_paused, cash_usd, invested_usd, equity_usd,
        lifetime_income_usd, pot_cap_usd, stopped, index_core, positions, prices_missing,
        pending_approvals, open_orders, prices_source, next_rebalance, next_trading_window.
        """
        status = self.engine.status()
        now = utc_now()
        prices = status.get("prices") or {}
        positions = []
        for symbol, held in sorted(status["positions"].items()):
            quantity = float(held["quantity"])
            price = prices.get(symbol, held.get("avg_cost", 0.0))
            positions.append({"symbol": symbol, "quantity": quantity, "value_usd": round(quantity * float(price), 2)})
        pending = []
        for item in status["pending_approvals"]:
            order = item.get("order", {}) if isinstance(item.get("order"), dict) else {}
            pending.append({
                "id": str(item.get("id", "?")), "side": str(order.get("side", "?")), "symbol": str(order.get("symbol", "?")),
                "notional_usd": _order_amount(order, prices), "expires_at": _moment_text(item.get("expires_at")),
            })
        orders = [
            {"symbol": str(order.get("symbol") or "?"), "side": str(order.get("side") or "?"),
             "notional_usd": _order_amount(order, prices), "status": str(order.get("state") or "?")}
            for order in status["open_orders"]
        ]
        core_weight = float(status.get("core_weight", 0.0))
        return {
            "mode": status["mode"],
            "live_paused": bool(status.get("live_paused")),
            "trading_paused": str(status.get("trading_paused") or ""),
            "cash_usd": float(status["cash_usd"]),
            "invested_usd": float(status["invested_usd"]),
            "equity_usd": float(status["equity_usd"]),
            "lifetime_income_usd": float(status["lifetime_income_usd"]),
            "pot_cap_usd": float(status["pot_cap_usd"]),
            "stopped": bool(status["stopped"]),
            "index_core": f"{core_weight * 100:.0f}% in {status.get('core_symbol')}" if core_weight > 0 else "off",
            "positions": positions,
            "prices_missing": [str(symbol) for symbol in status.get("prices_missing") or []],
            "pending_approvals": pending,
            "open_orders": orders,
            "prices_source": self._prices_source(),
            "next_rebalance": self._next_rebalance(now),
            "next_trading_window": window_text(now),
        }

    def _prices_source(self) -> str:
        if self.quote.live_quotes():
            return "Robinhood live quotes"
        info = self.history.info()
        if info.get("source") == "broker":
            return f"Robinhood monthly closes through {info.get('last_month')}"
        return f"bundled sample month-end prices through {info.get('last_month')} (not live quotes)"

    def _next_rebalance(self, now: datetime) -> str:
        from .runner import month_state  # the runner owns the month markers

        if month_state(self, scheduler.month_key(now)) in ("done", "ended"):
            local = scheduler.to_new_york(now)
            year, month = local.year + (local.month == 12), local.month % 12 + 1
            first = scheduler.first_trading_day(year, month)
            midnight = local.replace(year=first.year, month=first.month, day=first.day, hour=0, minute=0, second=0,
                                     microsecond=0)
            return _window_label(*scheduler.next_window(midnight))  # this month is finished: next month's first window
        return window_text(now)  # this month's run goes on in the window open now, else the next one

    def press_stop(self) -> None:
        """The owner typed !stop in Discord: the same STOP file as the dashboard's Stop button."""
        stop_file = self.engine.stop_file
        stop_file.parent.mkdir(parents=True, exist_ok=True)
        if not stop_file.exists():
            stop_file.write_text(f"Stopped with !stop in Discord at {utc_now_iso()}\n", encoding="utf-8")
            self.ledger.log("stop", "!stop typed in Discord: no new buys until Resume", {"by": "discord"})

    def press_resume(self) -> None:
        """The owner typed !resume in Discord: removes the STOP file, like the dashboard's Resume button."""
        stop_file = self.engine.stop_file
        if stop_file.exists():
            stop_file.unlink()
            self.ledger.log("resume", "!resume typed in Discord: buying is allowed again", {"by": "discord"})

    def press_halt(self) -> bool:
        """1.4.0: the owner typed !halt in Discord. Nothing is sent to the broker until !unhalt."""
        return self.engine.set_halt("!halt typed in Discord", "the owner (Discord)")

    def press_unhalt(self) -> bool:
        return self.engine.lift_halt("the owner (Discord)")

    def status_extras(self) -> dict:
        now = utc_now()
        opens, closes = scheduler.next_window(now)
        from . import risk  # here, not at the top: risk imports nothing from app, but app is imported early

        cfg = self.engine.cfg
        ceiling = risk.hands_free_month_cap(cfg)
        month = now.isoformat()[:7]
        return {
            "hands_free": {  # 1.3.0: how much may go out this month without asking, and how much already did
                "month": month,
                "ask_above_usd": float(cfg.approval_threshold_usd),
                "month_cap_usd": ceiling if math.isfinite(ceiling) else None,
                "used_usd": round(self.engine.hands_free_usd(month), 2),
            },
            "prices_info": self.history.info(),
            "notices": list(self.notices),
            "phone_approvals": self.phone_approvals,
            "version": __version__,
            "approval_window": {
                "open_now": scheduler.in_rebalance_window(now),
                "next_open": opens.isoformat(),
                "good_until": closes.isoformat(),  # an approval given now is good until then
            },
        }


def _window_label(opens: datetime, closes: datetime) -> str:
    start, end = scheduler.to_new_york(opens), scheduler.to_new_york(closes)
    return f"{start.strftime('%a %d %b %H:%M')}-{end.strftime('%H:%M')} New York time"


def window_text(now: datetime) -> str:
    """The trading window open now, else the next one: 'Mon 01 Dec 10:00-15:30 New York time'."""
    if scheduler.in_rebalance_window(now):
        midnight = scheduler.to_new_york(now).replace(hour=0, minute=0, second=0, microsecond=0)
        return _window_label(*scheduler.next_window(midnight))  # today's window, which is open now
    return _window_label(*scheduler.next_window(now))


def _moment_text(value: Any) -> str:
    """An ISO-8601 time as 'Wed 12 Nov 10:00 UTC' (as given when it cannot be read)."""
    try:
        return parse_ts(value).strftime("%a %d %b %H:%M UTC")
    except (TypeError, ValueError):
        return str(value)


def _order_amount(order: dict, prices: dict) -> float:
    """An order's dollar amount; for an order in shares, shares times the last known price."""
    amount = order.get("notional_usd")
    if isinstance(amount, (int, float)) and not isinstance(amount, bool) and math.isfinite(amount):
        return float(amount)
    quantity, price = order.get("quantity"), prices.get(order.get("symbol"))
    if isinstance(quantity, (int, float)) and isinstance(price, (int, float)) and math.isfinite(quantity * price):
        return round(float(quantity) * float(price), 2)
    return 0.0


def apply_safety_flags(env_file: dict[str, str]) -> None:
    """Honour DRY_RUN / TRIUMVIRATE_SANDBOX written in the home folder's .env.

    The file can only switch a safety flag ON for this process; it can never switch one off.
    """
    for name in ("DRY_RUN", "TRIUMVIRATE_SANDBOX"):
        if str(env_file.get(name, "")).strip().lower() in ("1", "true", "yes", "on"):
            os.environ[name] = "1"


def doctor_passed(paths: HomePaths) -> bool:
    """True when `doctor --broker` passed on this home for this version."""
    marker = read_json(paths.doctor_marker, {})
    return isinstance(marker, dict) and marker.get("version") == __version__ and marker.get("passed") is True


def open_connection(paths: HomePaths, env_file: dict[str, str]) -> tuple[Any, str]:
    """Open the Robinhood MCP connection. Returns (connection, '') or (None, reason).

    Never called in tests: with DRY_RUN or TRIUMVIRATE_SANDBOX set no connection is attempted.
    """
    if external_actions_blocked():
        return None, "DRY_RUN or TRIUMVIRATE_SANDBOX is set, so no broker connection is opened"
    try:
        from . import mcp_client  # imported lazily: optional, and never needed by tests

        callback_port = setting("MEOWTH_OAUTH_CALLBACK_PORT", env_file)
        return mcp_client.connect(paths.data, callback_port=int(callback_port) if callback_port else None), ""
    except Exception as exc:
        return None, f"the Robinhood connection could not be opened: {type(exc).__name__}: {exc}"


NOT_CONNECTING = "this command does not open the broker connection"


def _live_start(paths: HomePaths, cfg: Config, env_file: dict[str, str], connect: bool) -> tuple[RobinhoodBroker | None, Any, str]:
    """Try every condition for live trading. Returns (broker, connection, '') or (None, None, why not)."""
    allowed, why = live_gate(cfg, paths.home, None)
    if not paths.live_ok.is_file():
        return None, None, why
    if not doctor_passed(paths):
        return None, None, (
            "the broker check has not passed for this version: run "
            "`python -m meowth doctor --home <this folder> --broker` and fix what it reports"
        )
    account = setting("MEOWTH_ROBINHOOD_ACCOUNT", env_file)
    if account is None:
        return None, None, "MEOWTH_ROBINHOOD_ACCOUNT is not set in the home folder's .env"
    if not connect:
        return None, None, NOT_CONNECTING
    connection, why = open_connection(paths, env_file)
    if connection is None:
        return None, None, why
    candidate = RobinhoodBroker(connection.call_tool, account, Ledger(":memory:"))
    allowed, why = live_gate(cfg, paths.home, candidate)
    if not allowed:
        connection.close()
        candidate.ledger.close()
        return None, None, why
    return candidate, connection, ""


def build_runtime(home: Path, dry_run: bool = False, connect: bool = False) -> Runtime:
    """Load config and open the ledger, approvals and engine for a home folder.

    `connect=True` lets a live-configured home (or a practice home with MEOWTH_BROKER_QUOTES=1)
    open the broker connection. Without it everything runs from local files.
    """
    paths = ensure_home(home)
    cfg = load_config(paths.config)
    # 1.9.8: holdings moved into the account that are not on the owner's list are judged like young funds
    if cfg.adopt_transfers:
        cfg = adopted.merge_into(cfg, adopted.symbols(paths.home))
    env_file = load_env_file(paths.home)
    apply_safety_flags(env_file)
    pricebook = PriceBook(paths.home)

    mode, reason, books = "practice", "config mode is 'practice'", "practice"
    live_broker: RobinhoodBroker | None = None
    reader: Any = None
    connection: Any = None
    wants_quotes = (setting("MEOWTH_BROKER_QUOTES", env_file) or "").lower() in ("1", "true", "yes", "on")

    if cfg.mode == "live":
        live_broker, connection, reason = _live_start(paths, cfg, env_file, connect)
        if live_broker is not None:
            mode, books, reader = "live", "live", live_broker
        else:
            if connect:  # a command that only reads the saved books has nothing to warn about
                log.warning("Config asks for live trading but it is not active; nothing is traded: %s", reason)
            # Real money is never mixed with or mistaken for practice money: show the live books
            # when this home has them, else the practice books, and trade neither.
            books = "live" if paths.ledger("live").is_file() else "practice"
    elif connect and wants_quotes:
        connection, why = open_connection(paths, env_file)
        if connection is None:
            log.info("Practice mode uses the bundled sample prices: %s", why)
        else:
            reader = MarketData(connection.call_tool)

    # The live ledger file is created only after every live condition has passed, never before.
    ledger = Ledger(paths.ledger(books))
    if live_broker is not None:
        live_broker.ledger.close()
        live_broker.ledger = ledger
    if cfg.mode == "practice" and cfg.pot_cap_usd > 0:
        try:
            if ledger.record_deposit(cfg.pot_cap_usd, PRACTICE_DEPOSIT_ID):
                ledger.log("practice", f"Practice mode started with pretend money: {cfg.pot_cap_usd:.2f} USD")
        except ValueError:
            pass  # the one practice deposit was made earlier with another pot cap; it is not repeated
    approvals = ApprovalStore(paths.approvals(books))
    # 1.9.0: standing quotes cover the funds only; a single company is quoted when it is held or planned.
    symbols = tuple(dict.fromkeys(cfg.fund_symbols() + (BENCHMARK_SYMBOL,)))
    quote = QuoteSource(pricebook, reader, symbols, require_fresh=(mode == "live"))
    history = HistorySource(
        pricebook, reader, cfg.allowlist, live=(mode == "live"), ledger=ledger,
        optional=cfg.stocks, min_optional_price=float(cfg.min_stock_price),
        optional_funds=cfg.optional_funds,
    )

    if mode == "live":
        broker: Any = live_broker
    elif cfg.mode == "live":
        broker = _NoBroker()
    else:
        broker = PaperBroker(ledger, quote)
    engine = Engine(
        cfg, ledger, broker, approvals, history.closes, quote, paths.home,
        dry_run=dry_run, paper_fallback=False if cfg.mode == "live" else True,
    )
    engine.live_book = books == "live"
    if cfg.mode == "live" and mode != "live":
        engine.trading_paused_reason = f"live trading is not active: {reason}"
    if mode == "live":
        engine.market_open = lambda: scheduler.market_is_open(utc_now())
        engine.off_hours_session = lambda: scheduler.off_hours_session(utc_now())  # 1.6.0
    runtime = Runtime(
        paths=paths, cfg=cfg, mode=mode, mode_reason=reason, books=books, ledger=ledger, approvals=approvals,
        pricebook=pricebook, quote=quote, history=history, engine=engine, live_broker=live_broker,
        env_file=env_file, connection=connection,
    )
    engine.status_extras = runtime.status_extras
    engine.supervised_live = True  # 1.4.0: the first real order is checked before hands-free may apply
    if external_actions_blocked():  # 1.5.0: a test or dry run never touches the fleet's real allocation files
        engine.allocation_folder = paths.data / "fleet_rehearsal"
    for note in unreachable_settings(cfg):
        log.warning("Settings that cannot be carried out: %s", note)
    return runtime


def dashboard_port(env_file: dict[str, str], override: int | None = None) -> tuple[int, bool]:
    """(port, explicitly chosen). Explicit ports are never silently replaced by another one."""
    if override is not None:
        return override, True
    raw = setting("MEOWTH_DASHBOARD_PORT", env_file)
    if raw is not None:
        try:
            port = int(raw)
        except ValueError as exc:
            raise ValueError("MEOWTH_DASHBOARD_PORT in .env must be a whole number") from exc
        if not 0 < port < 65536:
            raise ValueError("MEOWTH_DASHBOARD_PORT in .env must be from 1 to 65535")
        return port, True
    return DEFAULT_DASHBOARD_PORT, False
