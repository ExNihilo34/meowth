"""The engine: plans the monthly rebalance and carries it out through the hard limits.

The strategy proposes; this module decides in code what may actually be sent. Every guard, limit
and store is passed explicitly into the calls that use it. Nothing here changes configuration.

One open-order book. Every order sent gets a durable record in the ledger (order events). Until
an order is filled, closed at the broker or proven never placed it
  * reserves its dollars: they are taken off the cash and added to the invested value that
    risk.check_order sees, whatever the calendar day;
  * blocks any new order for the same fund and side (rebalance and liquidate alike);
  * is listed in status()["open_orders"].
With the practice broker every order fills at once, so the book is always empty there.
"""

from __future__ import annotations

import dataclasses
import hashlib
import logging
import math
import os
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from . import adopted as adopted_file
from . import drift, ranking, risk, scheduler
from .approvals import ApprovalStore
from .broker import PaperBroker, order_ref
from .config import Config, unreachable_settings
from .data import PriceError
from .ledger import Ledger
from .strategy import CASH, blend_with_core, momentum_trend_targets, wide_targets
from .util import atomic_write_json, dry_run_env, money, parse_ts, utc_now

log = logging.getLogger(__name__)

STOP_FILE = "STOP"
# 1.4.0: the stronger switch. While this file exists NOTHING is sent to a broker: no buy, no sell, no
# liquidation. (Meowth never cancels orders, so orders already at the broker stay as they are.)
HALT_FILE = "HALT"
HALT_TEXT = (
    "Meowth is halted: nothing is sent to the broker until the halt is lifted (!unhalt, or Lift the halt in the "
    "window). Orders already at the broker are not cancelled"
)
LIVE_PROOF_FILE = "live_proof.json"  # in <home>/data: written once the first real order has been checked
CASH_TOLERANCE_USD = 0.01
# Book states of a real order that may have reached the broker (see Engine._first_live_order).
_MAYBE_AT_BROKER = frozenset({"sending", "sent", "submitted", "uncertain", "not_found", "filled"})
LIVE_OK_FILE = "LIVE_OK"
# Order states that count toward the month's hands-free dollars (see Engine.hands_free_usd).
_HANDS_FREE_COUNTED = frozenset({"sending", "sent", "submitted", "uncertain", "not_found", "filled"})
ATTENTION_FILE = "NEEDS_ATTENTION"
BENCHMARK_SYMBOL = "SPY"
_GATE_CACHE_SECONDS = 300.0
_NEVER_PLACED = (None, "retry", "dry_run")
_SHARE_TOLERANCE = 0.0001
MAX_RESENDS = 2  # an order the broker never confirmed is sent again at most twice, then the owner decides
IN_FLIGHT = ("pending_approval", "waiting_for_sells", "waiting_for_check", "open", "submitted", "uncertain", "not_found")


class PendingList(list):
    """The pending approvals as a list that also compares equal to their count.

    The contract names the status key `pending_approvals` without fixing whether it holds the
    approvals or how many there are; this serialises as a JSON list and equals len() as a number.
    """

    __hash__ = None  # type: ignore[assignment]

    def __eq__(self, other: object) -> bool:
        if isinstance(other, int) and not isinstance(other, bool):
            return len(self) == other
        return list.__eq__(self, other)

    def __ne__(self, other: object) -> bool:
        return not self.__eq__(other)


def live_gate(cfg: Config, home: Path, broker: Any) -> tuple[bool, str]:
    """(True, '') only when every condition for live trading holds; else (False, why not)."""
    if cfg.mode != "live":
        return False, "config mode is 'practice'"
    if not (Path(home) / LIVE_OK_FILE).is_file():
        return False, f"no {LIVE_OK_FILE} file in the home folder (the owner creates it to allow live trading)"
    check = getattr(broker, "agentic_allowed", None)
    if not callable(check):
        return False, "no live broker connection, so the account cannot be confirmed as agent-enabled"
    try:
        outcome = check()
    except Exception as exc:  # a failed check must never unlock live trading
        return False, f"the account check failed: {type(exc).__name__}: {exc}"
    allowed, why = outcome if isinstance(outcome, tuple) else (outcome, "")
    if allowed is not True:
        return False, why or "get_accounts does not report agentic_allowed true for the account"
    return True, ""


def amounts_match(approved: Any, wanted: float) -> bool:
    """True when an order amount is within 2% or 1 USD (whichever is larger) of the approved one."""
    if isinstance(approved, bool) or not isinstance(approved, (int, float)) or not math.isfinite(approved):
        return False
    return abs(float(approved) - wanted) <= max(0.02 * abs(float(approved)), 1.0)


# 1.6.0: outside regular hours few people trade, so a quote can be a poor one. An order goes out then only
# when buyers and sellers are at most 0.5% apart and the price is within 5% of the last known one.
OFF_HOURS_MAX_SPREAD = 0.005
OFF_HOURS_MAX_DRIFT = 0.05


class Engine:
    """Plans, checks and sends orders for one home folder."""

    def __init__(
        self,
        cfg: Config,
        ledger: Ledger,
        broker: Any,
        approvals: ApprovalStore,
        month_end_closes: Callable[[], dict[str, list[float]]],
        quote: Callable[[str], float],
        home: str | os.PathLike,
        dry_run: bool = False,
        *,
        paper_fallback: bool = True,
    ) -> None:
        cfg.validate()
        self.cfg = cfg
        self.ledger = ledger
        self.broker = broker
        self.approvals = approvals
        self.month_end_closes = month_end_closes
        self.quote = quote
        self.home = Path(home)
        self.dry_run = bool(dry_run)
        self.paper_fallback = bool(paper_fallback)
        # Set by the application; the defaults keep the Engine usable on its own.
        self.live_book = False  # True when the ledger holds real money
        self.trading_paused_reason: str | None = None  # set when no order of any kind may be sent
        self.market_open: Callable[[], bool] | None = None  # live orders only while this returns True
        # 1.6.0: live mode sets this to "which session is it now" ('extended_hours', 'all_day_hours' or None).
        # With extended_hours = true in config.toml, whole-share limit orders may then go out in that session.
        self.off_hours_session: Callable[[], str | None] | None = None
        self.notify: Callable[[str], None] | None = None  # owner notices (Discord)
        self.status_extras: Callable[[], dict] | None = None  # extra, non-contract status fields
        # 1.4.0, set by the application for a real-money book: until the first real order has been checked
        # against the broker's own list, every order needs the owner's yes and only one may be on its way;
        # and a live buy is never sized from more cash than the broker shows.
        self.supervised_live = False
        # 1.5.0: with pot_source = "buying_power" (live only) the pot is the money really in Meowth's own
        # account (1.5.1: all of it by default). self.cfg is then a copy of the owner's settings with that pot; see apply_money_limit.
        self.allocation_folder: Path | None = None  # None = the fleet's folder; the application names a rehearsal one
        self._owner_cfg: Config | None = None
        self._applied_cfg: Config | None = None
        # 1.7.0: what Meowth chose for itself with Zapp (partners.py), set by the runner. It lies on top of the
        # owner's settings for a whole month's rebalance at a time (see _partnered); money limits only ever lower.
        # 1.7.1: the broker's buying power at its last good read, with the time: (usd, time.time()). Every read
        # of it anywhere in Meowth refreshes this, and the loop reads it once a minute (watch_buying_power).
        self.buying_power_seen: tuple[float, float] | None = None
        self.partner_values: dict[str, Any] = {}
        self._partner_month: str | None = None
        self._partner_frozen: dict[str, Any] = {}
        self.money_limit_source = "fixed"
        self.money_limit_note = ""
        self._fallback: PaperBroker | None = None
        self._gate: tuple[float, bool, str] | None = None
        self._trade_lock = threading.RLock()  # one trading action at a time (loop thread, dashboard thread)
        self._broker_quantities: dict[str, float] | None = None
        self._books_unverified: str | None = None
        self._note_waits: dict[str, datetime] = {}  # 2.14.0: moved-in shares whose note could not be written, since when
        self._books_issues: list[str] | None = None  # what the last check_books returned
        self._flagged: set[str] = set()  # open orders the last check_books raised needs-attention for
        self._logged_lines: dict[str, str] = {}
        self.last_skip: str | None = None  # why the last rebalance attempt did nothing (None: it ran)

    # ------------------------------------------------------------------ facts

    @property
    def stop_file(self) -> Path:
        return self.home / STOP_FILE

    @property
    def attention_file(self) -> Path:
        return self.home / ATTENTION_FILE

    def stopped(self) -> bool:
        """True while the kill-switch file exists in the home folder."""
        return self.stop_file.exists()

    def needs_attention(self) -> bool:
        """True while the durable needs-attention file exists: no new buys until it is resolved."""
        return self.attention_file.exists()

    # ------------------------------------------------------------------ halt (1.4.0)

    @property
    def halt_file(self) -> Path:
        return self.home / HALT_FILE

    def halted(self) -> bool:
        """True while the HALT file exists: nothing at all is sent to a broker."""
        return self.halt_file.exists()

    def halt_reason(self) -> str:
        """Why and by whom the halt was set ('' when not halted or unreadable)."""
        try:
            return self.halt_file.read_text(encoding="utf-8").strip().splitlines()[0][:300]
        except (OSError, IndexError):
            return ""

    def set_halt(self, why: str, by: str) -> bool:
        """Create the HALT file. False when it was there already (the first reason is kept)."""
        if self.halted():
            return False
        self.halt_file.parent.mkdir(parents=True, exist_ok=True)
        text = " ".join(str(why).split())[:240] or "no reason given"
        self.halt_file.write_text(f"Halted by {by} at {utc_now().isoformat(timespec='seconds')}: {text}\n", encoding="utf-8")
        self.ledger.log("halt", f"HALT set by {by}: {text}. {HALT_TEXT}", {"by": by})
        log.warning("HALT set by %s: %s", by, text)
        if by == "Meowth":
            self._tell(f"Meowth HALTED itself: {text}. Nothing is sent to the broker until you lift the halt (!unhalt).")
        return True

    def lift_halt(self, by: str) -> bool:
        """Remove the HALT file. False when there was none."""
        if not self.halted():
            return False
        self.halt_file.unlink()
        self.ledger.log("halt", f"Halt lifted by {by}: orders may be sent again, inside every limit", {"by": by, "lifted": True})
        log.warning("Halt lifted by %s", by)
        return True

    # ------------------------------------------------------------------ first real order (1.4.0)

    @property
    def live_proof_file(self) -> Path:
        return self.home / "data" / LIVE_PROOF_FILE

    def live_proven(self) -> bool:
        """True once the first real order was checked against the broker's own order list."""
        return self.live_proof_file.is_file()

    def _first_live_order(self) -> dict | None:
        """The oldest real order in the books that may have reached the broker (None: none yet)."""
        for order in self.ledger.orders_book():
            if order["data"].get("live") and order["status"] in _MAYBE_AT_BROKER:
                return order
        return None

    def check_live_proof(self, broker: Any = None) -> bool | None:
        """Check the first real order once it has filled. True: proven (now or before). False: it did
        not match and Meowth halted itself. None: nothing to check yet, or the broker could not be read.

        Read-only at the broker (its order list). Exactly these things are checked: the books hold the
        broker's order id for the order; the broker's list shows that id; and the broker shows no more
        orders for that fund, side and day than the books do (a repeated send did not place a second one).
        """
        if self.live_proven():
            return True
        if not self.supervised_live or self.is_dry_run():
            return None
        with self._trade_lock:
            first = self._first_live_order()
            if first is None or first["status"] != "filled":
                return None
            broker = broker if broker is not None else self.broker
            listing = getattr(broker, "all_orders", None)
            if not callable(listing):
                return None
            try:
                at_broker = listing()
            except Exception as exc:
                log.warning("The first real order could not be checked yet: %s", exc)
                return None
            data = first["data"]
            symbol, side, order_id = data.get("symbol"), data.get("side"), data.get("order_id")
            day = str(first["first_ts"])[:10]
            same = [
                o for o in at_broker
                if o.get("symbol") == symbol and str(o.get("side", "")).lower() == side and str(o.get("created_at", ""))[:10] == day
            ]
            mine = [
                o for o in self.ledger.orders_book()
                if o["data"].get("symbol") == symbol and o["data"].get("side") == side
                and str(o["first_ts"])[:10] == day and o["data"].get("order_id")
            ]
            problems = []
            if not isinstance(order_id, str) or not order_id:
                problems.append("the books hold no broker order id for it")
            elif order_id not in {o.get("id") for o in at_broker}:
                problems.append("the broker's order list does not show the order id the books hold")
            if len(same) > len(mine):
                problems.append(
                    f"the broker shows {len(same)} {side} order(s) for {symbol} on {day}, the books hold {len(mine)}"
                )
            if problems:
                self.set_halt(f"the first real order ({side} {symbol}) did not check out: " + "; ".join(problems)
                              + ". Compare with the Robinhood app before lifting the halt", "Meowth")
                return False
            from . import __version__  # here: engine is imported by the package's own __init__ chain

            proof = {
                "version": __version__, "verified_at": utc_now().isoformat(timespec="seconds"),
                "ref_id": first["ref_id"], "order_id": order_id, "symbol": symbol, "side": side, "day": day,
                "broker_orders_that_day": len(same), "book_orders_that_day": len(mine),
                "checked": ["books hold the broker's order id", "the broker lists that id",
                            "the broker shows no extra order for the same fund, side and day"],
            }
            self.live_proof_file.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(self.live_proof_file, proof)
            self.ledger.log("proof", f"First real order checked against Robinhood's own list ({side} {symbol}): one order, "
                                     "the right id. Hands-free may now apply", proof)
            self._tell(f"Meowth: the first real order ({side} {symbol}) checked out against Robinhood's list. "
                       "From here on your hands-free settings apply.")
            return True

    def is_dry_run(self) -> bool:
        return self.dry_run or dry_run_env()

    def effective_mode(self) -> tuple[str, str]:
        """('live', '') when the live gate passes, else ('practice', reason)."""
        if self.cfg.mode != "live" or not (self.home / LIVE_OK_FILE).is_file():
            return "practice", live_gate(self.cfg, self.home, None)[1]
        now = time.monotonic()
        if self._gate is None or now - self._gate[0] > _GATE_CACHE_SECONDS or now < self._gate[0]:
            allowed, why = live_gate(self.cfg, self.home, self.broker)
            self._gate = (now, allowed, why)
            if not allowed:
                log.warning("Live trading is not allowed right now: %s", why)
        return ("live", "") if self._gate[1] else ("practice", self._gate[2])

    def recheck_gate(self) -> None:
        """Forget the cached account check so the next look asks the broker again."""
        self._gate = None

    def _is_live_now(self) -> bool:
        return bool(getattr(self.broker, "is_live", False)) and self.effective_mode()[0] == "live"

    def _order_broker(self) -> Any | None:
        """The broker orders go to. A live broker is used only when the live gate passes."""
        if self.trading_paused_reason:
            return None
        if not getattr(self.broker, "is_live", False):
            return self.broker
        if self.effective_mode()[0] == "live":
            return self.broker
        if not self.paper_fallback or self.live_book:
            return None
        if self._fallback is None:
            self._fallback = PaperBroker(self.ledger, self.quote)
        return self._fallback

    def _why_no_broker(self) -> str:
        if self.trading_paused_reason:
            return self.trading_paused_reason
        return "live trading is not allowed (" + (self.effective_mode()[1] or "no broker is available") + ")"

    def _price(self, symbol: str) -> float:
        try:
            price = self.quote(symbol)
        except Exception as exc:
            raise PriceError(f"no quote for {symbol}: {type(exc).__name__}: {exc}") from exc
        if isinstance(price, bool) or not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0:
            raise PriceError(f"unusable quote for {symbol}: {price!r}")
        return float(price)

    def _invested(self, positions: dict[str, dict]) -> tuple[float, dict[str, float]]:
        prices = {symbol: self._price(symbol) for symbol in positions}
        return sum(positions[s]["quantity"] * prices[s] for s in positions), prices

    def _invested_for_risk(self, positions: dict[str, dict]) -> float:
        """Invested value for the pot cap: per fund, the larger of the ledger's and the broker's quantity."""
        invested, prices = self._invested(positions)
        for symbol, quantity in (self._broker_quantities or {}).items():
            extra = quantity - positions.get(symbol, {}).get("quantity", 0.0)
            if extra > _SHARE_TOLERANCE:
                price = prices[symbol] if symbol in prices else self._price(symbol)
                invested += extra * price
        return invested

    def _orders_today(self, day: str) -> int:
        return max(self.ledger.orders_today(day), self.ledger.order_refs_on(day))

    def _facts(self, day: str, exclude_ref: str | None = None) -> tuple[float, float, int]:
        """(cash, invested, orders today) as risk.check_order must see them.

        Open buy orders are reserved: taken off the cash and added to the invested value. An
        order that is being sent again does not count against itself (`exclude_ref`).
        """
        reserved = sum(
            self._reserved(order["data"]) for order in self.ledger.open_orders()
            if order["data"].get("side") == "buy" and order["ref_id"] != exclude_ref
        )
        invested = round(self._invested_for_risk(self.ledger.positions()) + reserved, 6)
        return self.ledger.cash_usd() - reserved, invested, self._orders_today(day)

    def hands_free_usd(self, month: str) -> float:
        """Dollars of this month's rebalance orders that went to a broker without the owner's approval.

        An order counts from the moment it is being sent (it may have reached the broker) and stops
        counting only when it is proven dead: refused, rejected, closed unfilled, or never placed.
        """
        total = 0.0
        for order in self.ledger.orders_book():
            data = order["data"]
            if data.get("kind") != "rebalance" or data.get("month") != month or data.get("approval_id") is not None:
                continue
            if order["status"] not in _HANDS_FREE_COUNTED:
                continue
            # A live fill records what it really cost (filled_usd); a practice fill and every order still
            # on its way only have the size that was asked for. Never count nothing for a sent order.
            for name in ("filled_usd", "notional_usd") if order["status"] == "filled" else ("notional_usd",):
                amount = data.get(name)
                if isinstance(amount, (int, float)) and not isinstance(amount, bool) and math.isfinite(amount) and amount > 0:
                    total += float(amount)
                    break
        return round(total, 6)

    def _buy_hold(self, live: bool) -> str:
        """Why no buy may be sent right now ('' when buys are fine). Live books only."""
        if live and self.needs_attention():
            return "Meowth needs attention (see the NEEDS_ATTENTION file): " + "; ".join(self.attention_text()[:3])
        if live and self._books_unverified:
            return self._books_unverified
        return ""

    def trading(self) -> Any:
        """The re-entrant lock every trading action takes (rebalance, liquidate, settle)."""
        return self._trade_lock

    def settle_command(self, ref: str) -> str:
        """What the owner runs for an order Meowth has stopped trying to resolve.

        Both forms, neither assumed, and never with --yes: each first prints a preview.
        """
        base = f'python -m meowth settle --home "{self.home}" --ref {ref[:8]}'
        return (
            f"{base} --cancelled   (if the app shows it cancelled or not at all)   OR   "
            f"{base} --filled --quantity Q --price P   (if the app shows it filled). "
            "Each prints a preview and records nothing: add --yes only after reading the preview"
        )

    def _gave_up(self, order: dict, moment: datetime) -> bool:
        """True when Meowth has stopped trying to resolve an open order by itself.

        Its re-sends are used up, or needs-attention was raised for it, or it has been open
        (also: waiting in the Robinhood app) for more than a trading day.
        """
        data = order["data"]
        unconfirmed = order["status"] in ("uncertain", "not_found") and not data.get("order_id")
        return (
            order["ref_id"] in self._flagged
            or (unconfirmed and int(data.get("resends", 0)) >= MAX_RESENDS)
            or self._is_stale(order, moment)
        )

    def _line_once(self, key: str, kind: str, message: str, when: str, data: dict | None = None) -> None:
        """Write an activity line once per subject and wording, not once per attempt."""
        if self._logged_lines.get(key) == message:
            return
        self._logged_lines[key] = message
        self.ledger.log(kind, message, data, ts=when)

    # ------------------------------------------------------------------ the open-order book

    def open_orders(self) -> list[dict]:
        """Orders that are not yet filled, closed or proven never placed, oldest first."""
        result = []
        for order in self.ledger.open_orders():
            data = order["data"]
            stuck = self._gave_up(order, utc_now())
            result.append(
                {
                    "ref_id": order["ref_id"],
                    "symbol": data.get("symbol"),
                    "side": data.get("side"),
                    "notional_usd": data.get("notional_usd"),
                    "quantity": data.get("quantity"),
                    "state": order["status"],
                    "since": order["first_ts"],
                    "order_id_known": bool(data.get("order_id")),
                    "waiting_in_app": bool(data.get("waiting_in_app")),
                    "resends": int(data.get("resends", 0)),
                    "note": data.get("note", ""),
                    "waiting_for": self._waiting_for(order),
                    # the settle command is offered only once Meowth has stopped trying by itself
                    "stuck": stuck,
                    "still_checking": not stuck and order["status"] in ("uncertain", "not_found"),
                    "settle_command": self.settle_command(order["ref_id"]) if stuck else "",
                }
            )
        return result

    @staticmethod
    def _waiting_for(order: dict) -> str:
        """Plain words on what an open order is waiting for."""
        data = order["data"]
        if data.get("waiting_in_app"):
            return "waiting for you: approve or decline it in the Robinhood app"
        if order["status"] == "not_found" and int(data.get("resends", 0)) >= MAX_RESENDS:
            return "never confirmed by the broker and not sent again: check the Robinhood app, then settle it"
        return {
            "sending": "being sent",
            "submitted": "received by the broker, not filled yet",
            "uncertain": "outcome unknown; Meowth is looking it up and will not send it twice",
            "not_found": "the broker has no record of it; it is sent again under the same reference (at most twice, once a day)",
        }.get(order["status"], str(order["status"]))

    @staticmethod
    def _is_stale(order: dict, moment: datetime) -> bool:
        """True when an open order was first sent more than one trading day ago.

        An order the broker has proven it does not hold, and that may still be sent again, gets
        two more trading days: that is the time its bounded re-sends need.
        """
        sent = parse_ts(order["first_ts"])
        sent_day, today = scheduler.new_york_day(sent), scheduler.new_york_day(moment)
        data = order["data"]
        if order["status"] == "not_found" and not data.get("order_id") and int(data.get("resends", 0)) < MAX_RESENDS:
            return sent_day < scheduler.previous_trading_day(scheduler.previous_trading_day(today))
        return sent_day < scheduler.previous_trading_day(today) or (
            sent_day < today and (moment - sent).total_seconds() > 86400
        )

    @staticmethod
    def _reserved(order: dict) -> float:
        value = order.get("notional_usd")
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        return float(value) if ok else 0.0

    def _sweep_interrupted(self) -> None:
        """An order left in 'sending' was interrupted before the broker was asked: it was never placed."""
        for order in self.ledger.open_orders():
            if order["status"] == "sending" and self.ledger.find_fill(order["ref_id"]) is None:
                self.ledger.update_order(order["ref_id"], "retry", note="interrupted before it was sent")

    def reconcile_open(self) -> list[dict]:
        """Ask the live broker about every open order (under the trading lock)."""
        reconcile = getattr(self.broker, "reconcile_open", None)
        if not callable(reconcile) or self.is_dry_run():
            return []
        with self._trade_lock:
            self._sweep_interrupted()
            return reconcile()

    # ------------------------------------------------------------------ books versus broker

    def check_books(self, now: str | None = None) -> list[str] | None:
        """Live only: compare the ledger with the broker's positions and look for stale orders.

        Returns the list of differences (empty when the books agree), or None when the check
        does not apply or the broker could not be read. On a difference the NEEDS_ATTENTION file
        is written (no new buys while it exists) and the owner is told once. The file is removed
        when the books agree again; when the owner deletes it, the same difference is not raised
        a second time.
        """
        self._books_issues = None
        read = getattr(self.broker, "broker_positions", None)
        if not callable(read) or not self._is_live_now() or self.is_dry_run():
            return None
        moment = parse_ts(now) if now is not None else utc_now()
        try:
            reported = read()
        except Exception as exc:
            self._books_unverified = f"the broker's positions could not be read ({type(exc).__name__}: {exc})"
            log.warning("Books not verified: %s", self._books_unverified)
            return None
        self._books_unverified = None
        self._broker_quantities = dict(reported)
        held = {symbol: item["quantity"] for symbol, item in self.ledger.positions().items()}
        open_orders = self.ledger.open_orders()
        in_flight = {order["data"].get("symbol") for order in open_orders}
        if not open_orders and getattr(self.owner_cfg(), "adopt_transfers", False):
            self._repair_adopted_notes()
            if self._adopt_transfers(held, reported, moment):  # 1.9.1
                held = {symbol: item["quantity"] for symbol, item in self.ledger.positions().items()}

        if open_orders:  # 2.15.1: nothing is taken in meanwhile, so the hour of the waiting ones starts again after it
            self._note_waits = dict.fromkeys(self._note_waits, moment)
        self._note_waits = {s: since for s, since in self._note_waits.items() if reported.get(s, 0.0) > held.get(s, 0.0)}

        def differs(symbol: str) -> bool:
            ours, theirs = held.get(symbol, 0.0), reported.get(symbol, 0.0)
            return abs(ours - theirs) > max(_SHARE_TOLERANCE, 0.001 * max(ours, theirs))

        adopting = bool(getattr(self.owner_cfg(), "adopt_transfers", False))
        issues: list[str] = []
        for symbol in sorted(set(held) | set(reported)):
            if (
                adopting and not open_orders and reported.get(symbol, 0.0) > held.get(symbol, 0.0)
                and adopted_file.in_grace(self.home, symbol, moment)
            ):
                continue  # 1.9.8: moved-in shares still waiting for a price: not a difference for GRACE_DAYS
            waiting = self._note_waits.get(symbol)
            if waiting is not None and reported.get(symbol, 0.0) > held.get(symbol, 0.0):
                if moment - waiting < timedelta(hours=1):
                    continue  # 2.14.0: their note could not be written just now: tried again at the next check
                issues.append(f"{symbol}: shares were moved in, but {adopted_file.FILE_NAME} in the data folder cannot be written, "
                              "so they are not in Meowth's books yet")
                continue
            if symbol not in in_flight and differs(symbol):  # a fund with an open order is "not yet known"
                issues.append(
                    f"{symbol}: Meowth's ledger has {held.get(symbol, 0.0):.4f} shares, "
                    f"Robinhood reports {reported.get(symbol, 0.0):.4f}"
                )
        stuck = False
        self._flagged = set()
        for order in open_orders:
            data = order["data"]
            what = f"the {data.get('side')} order for {data.get('symbol')} sent on {order['first_ts'][:10]}"
            fix = f" Check the Robinhood app first, then run ONE of: {self.settle_command(order['ref_id'])}"
            unconfirmed = order["status"] in ("uncertain", "not_found") and not data.get("order_id")
            if unconfirmed and int(data.get("resends", 0)) >= MAX_RESENDS:
                issues.append(f"{what} could not be confirmed after {MAX_RESENDS} more tries.{fix}")
            elif self._is_stale(order, moment):
                issues.append(f"{what} is still unresolved (state: {order['status']}).{fix}")
            elif unconfirmed and differs(str(data.get("symbol"))):
                issues.append(f"{what} has no confirmation, but the shares at Robinhood have changed.{fix}")
            else:
                continue
            stuck = True
            self._flagged.add(order["ref_id"])
        # Nothing is cleared while any fund still has an order in flight: it is not yet known to agree.
        self._attention(issues, may_clear=not in_flight, stuck=stuck)
        self._books_issues = issues
        return issues

    def _repair_adopted_notes(self) -> None:
        """2.14.0: holdings the books call taken in from off the list get their note back when the file lost it."""
        missing = adopted_file.in_books(self.ledger)  # also those on the loaded list: they may be there because of the note
        if not missing:
            return
        try:
            known = adopted_file.symbols(self.home, sure=True)
            for symbol, data in missing.items():
                if symbol not in known:
                    adopted_file.record_adopted(self.home, symbol, float(data.get("quantity") or 0.0),
                                                float(data.get("price") or 0.0), str(data.get("ts")))
                    log.warning("%s had lost %s; the note was written again from the books", adopted_file.FILE_NAME, symbol)
        except (OSError, TypeError, ValueError) as exc:
            log.warning("%s cannot be repaired right now: %s", adopted_file.FILE_NAME, exc)

    def _adopt_transfers(self, held: dict[str, float], reported: dict[str, float], moment: Any) -> list[str]:
        """1.9.1: take shares the owner moved into the account into the books (adopt_transfers = true).

        Only for a symbol on the owner's allow-list, only when Robinhood shows MORE shares than the books,
        and only while no order is open (the caller checks that), so a fill Meowth has not seen yet is never
        mistaken for a transfer. The extra shares are booked as a deposit of their value at the current price
        followed by a buy at that price: cash is unchanged, the pot grows by their value, and from then on the
        rule may keep or sell them like any holding. A symbol without a usable price is left for the next check.
        """
        # 1.9.8: a symbol off the allow-list is adopted too (owner, 2026-12-06: "please ensure that this does
        # not occur again in the future"). It is written to data/adopted_symbols.json; from the next start it is
        # on the allow-list as an optional fund, and until then it is held as it is (see target_weights).
        allowed = set(self.owner_cfg().allowlist)
        stamp = moment.isoformat()
        adopted: list[str] = []
        for symbol in sorted(reported):
            extra = reported[symbol] - held.get(symbol, 0.0)
            if extra <= max(_SHARE_TOLERANCE, 0.001 * reported[symbol]):
                continue
            try:
                price = float(self._price(symbol))
            except PriceError:
                price = float("nan")
            if not math.isfinite(price) or price <= 0:
                adopted_file.note_pending(self.home, symbol, stamp)  # tried again at the next check
                continue
            off_list = symbol not in allowed
            if off_list:
                # 2.10.0: noted BEFORE the shares are booked. Once booked they look like any holding, and without the
                # note the next rebalance would sell them as "not on the list". No note, no booking: next check again.
                try:
                    known = symbol in adopted_file.symbols(self.home, sure=True)
                    adopted_file.record_adopted(self.home, symbol, reported[symbol], price, stamp)
                except OSError as exc:
                    log.warning("%s cannot be written right now, so %s is taken in at the next check: %s",
                                adopted_file.FILE_NAME, symbol, exc)
                    self._note_waits.setdefault(symbol, moment)
                    continue
                self._note_waits.pop(symbol, None)
            ref = f"transfer-{symbol}-{stamp[:10]}-{reported[symbol]:.6f}"
            before = self.ledger.cash_usd()
            try:
                self.ledger.record_deposit(math.ceil(extra * price * 100.0) / 100.0 + 0.01, ref + "-value", ts=stamp)
                self.ledger.record_fill(symbol, "buy", extra, price, 0.0, ref, ts=stamp)
                left = round(self.ledger.cash_usd() - before, 6)
                if left > 0:
                    self.ledger.record_withdrawal(left, ref + "-rounding", ts=stamp)
            except ValueError as exc:
                log.warning("Transferred shares of %s could not be taken into the books: %s", symbol, exc)
                if off_list and not known:
                    try:
                        adopted_file.forget(self.home, symbol)
                    except OSError as again:
                        log.warning("%s still names %s: %s", adopted_file.FILE_NAME, symbol, again)
                continue
            text = f"{extra:.6f} shares of {symbol} (about {extra * price:.2f} USD) that were moved into the account"
            if off_list:
                text += " (not on the list in config.toml: judged like a young fund from the next start)"
            adopted_file.clear_pending(self.home, symbol)
            self.ledger.log(
                "transfer", f"Taken into Meowth's books: {text}",
                {"symbol": symbol, "quantity": extra, "price": price, "external_id": ref, "off_list": off_list},
            )
            adopted.append(symbol)
        if adopted:
            self._tell(
                "Meowth: shares moved into the account are now part of the pot (" + ", ".join(adopted)
                + "). The rule decides at the next rebalance whether to keep or sell them."
            )
        return adopted

    def _attention(self, issues: list[str], may_clear: bool = True, stuck: bool = False) -> None:
        last = next(iter(self.ledger.activity(limit=1, kind="attention_state")), None)
        last_state = last["data"] if last else {}
        if not issues:
            if not may_clear:
                return
            if self.attention_file.exists():
                self.attention_file.unlink()
            if last_state.get("state") in ("raised", "acknowledged"):
                self.ledger.log(
                    "attention_state", "The books agree with Robinhood again; buying is allowed", {"state": "cleared"}
                )
                self._tell("Meowth: the books agree with Robinhood again.")
            return
        fingerprint = hashlib.sha256("\n".join(issues).encode("utf-8")).hexdigest()[:16]
        same = last_state.get("fingerprint") == fingerprint
        if self.attention_file.exists():
            if not same:
                self._write_attention(issues, fingerprint)
            return
        if same and last_state.get("state") in ("raised", "acknowledged"):
            if last_state.get("state") == "raised":  # the owner deleted the file after reading it
                self.ledger.log(
                    "attention_state", "The owner removed NEEDS_ATTENTION; the same difference is not raised again",
                    {"state": "acknowledged", "fingerprint": fingerprint},
                )
            elif stuck and last["ts"][:10] < utc_now().date().isoformat():
                # never silent: an order that still cannot finish is named again once a day
                message = "Still unresolved: " + "; ".join(issues)
                self.ledger.log(
                    "attention_state", message, {"state": "acknowledged", "fingerprint": fingerprint},
                    ts=utc_now().isoformat(),
                )
                self._tell("Meowth: " + message)
            return
        self._write_attention(issues, fingerprint)

    def _write_attention(self, issues: list[str], fingerprint: str) -> None:
        text = (
            "Meowth needs your attention. It places NO NEW BUYS while this file exists.\n"
            "Selling and Liquidate still work.\n\nWhat differs:\n"
            + "".join(f"  - {issue}\n" for issue in issues)
            + "\nWhat to do: open the Robinhood app and compare it with Meowth's dashboard. When the two\n"
            "agree again Meowth removes this file by itself. If you have checked and want Meowth to\n"
            "carry on anyway, delete this file.\n"
            f'To list every open order:  python -m meowth orders --home "{self.home}"\n'
        )
        self.attention_file.write_text(text, encoding="utf-8")
        message = "Needs attention, no new buys: " + "; ".join(issues)
        self.ledger.log("attention_state", message, {"state": "raised", "fingerprint": fingerprint, "issues": issues})
        self._tell("Meowth " + message)

    def _tell(self, text: str) -> None:
        if self.notify is None:
            return
        try:
            self.notify(text)
        except Exception as exc:
            log.warning("Owner notice could not be sent: %s", exc)

    def attention_text(self) -> list[str]:
        """The differences listed in the NEEDS_ATTENTION file (empty when there is none)."""
        try:
            lines = self.attention_file.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        return [line.strip()[2:] for line in lines if line.strip().startswith("- ")]

    # ------------------------------------------------------------------ planning

    def target_weights(self) -> dict[str, float]:
        """This month's target weights: the momentum rule blended with the index core."""
        closes = self.month_end_closes()
        if not isinstance(closes, dict):
            raise PriceError("month-end closes are not available")
        ranked = {symbol: closes[symbol] for symbol in self.cfg.allowlist if symbol in closes}
        wide = self.cfg.wide_rule()  # 1.8.0: None = no group and no family set, the 1.7 rule as it was
        young = tuple(getattr(self.cfg, "optional_funds", ()) or ())  # 1.9.2: judged on the history they have
        # A young fund with under two month-end closes is not in the table at all: it cannot be judged yet.
        self._unjudged = frozenset(symbol for symbol in young if symbol not in ranked)
        # 1.9.8: a holding adopted off the list since the last start is not in the price table yet: held as it is
        if getattr(self.cfg, "adopt_transfers", False):
            try:
                mine = adopted_file.symbols(self.home, sure=True)
            except OSError as exc:  # 2.10.0: unknown is not "none": planning without them would sell them
                raise PriceError(f"{adopted_file.FILE_NAME} cannot be read right now ({exc}); no plan is made") from exc
            # 2.14.0: a damaged or missing file reads as "none"; the books still know which holdings were taken in
            mine = {*mine, *(s for s in adopted_file.in_books(self.ledger) if s not in self.owner_cfg().allowlist)}
            self._unjudged |= frozenset(s for s in mine if s not in ranked)
        if wide is None:
            momentum = momentum_trend_targets(ranked, self.cfg.top_n, self.cfg.sma_months, short_ok=young)
        else:
            momentum = wide_targets(ranked, self.cfg.top_n, self.cfg.sma_months, short_ok=young, **wide)
        weights = blend_with_core(momentum, self.cfg.core_symbol, self.cfg.core_weight)
        self._last_ranked = frozenset(ranked)  # 1.9.9: for the reasons shown with a plan preview
        self._last_table = ranked  # 2.2.0: the closes the ranking was made from, for the same preview
        self._last_weights = dict(weights)
        return weights

    def plan_rebalance(self) -> list[dict]:
        """Orders that move the holdings to this month's targets: sells first, then buys.

        Target dollars per symbol = weight * min(pot cap, cash + invested value). Differences
        smaller than min_trade_usd are skipped. Raises PriceError when a price cannot be read.
        """
        weights = self.target_weights()
        positions = self.ledger.positions()
        cash = self.ledger.cash_usd()
        invested, prices = self._invested(positions)
        # 1.9.2: a held fund that is too new to judge is left exactly as it is (not sold, not added to), and its
        # value is kept out of the money the rule hands out, so the other targets still fit the cash there is.
        parked = {symbol for symbol in getattr(self, "_unjudged", ()) if positions.get(symbol, {}).get("quantity", 0.0) > 0}
        parked_value = 0.0
        for symbol in sorted(parked):
            price = prices[symbol] if symbol in prices else self._price(symbol)
            parked_value += positions[symbol]["quantity"] * price
        base = min(float(self.cfg.pot_cap_usd), cash + invested) - parked_value
        base = max(base, 0.0)
        sells: list[dict] = []
        buys: list[dict] = []
        for symbol in sorted((set(weights) - {CASH}) | set(positions)):
            if symbol in parked:
                continue
            weight = weights.get(symbol, 0.0)
            price = prices[symbol] if symbol in prices else self._price(symbol)
            held = positions.get(symbol, {}).get("quantity", 0.0)
            current = held * price
            target = weight * base
            difference = target - current
            if difference == 0 or abs(difference) < self.cfg.min_trade_usd:
                continue
            order = {
                "symbol": symbol,
                "side": "buy" if difference > 0 else "sell",
                "notional_usd": abs(difference),
                "quantity": None,
                "price": price,
                "target_usd": target,
                "current_usd": current,
                "target_weight": weight,
            }
            if difference < 0 and weight == 0.0:
                order["quantity"] = held  # leaving the position: sell every share, no dust
            (buys if difference > 0 else sells).append(order)
        band = float(getattr(self.cfg, "rebalance_band", 0.0) or 0.0)
        if band > 0.0:  # 1.11.0: small drifts are not worth an order (drift.py)
            wanted_in_holdings = (1.0 - float(weights.get(CASH, 0.0))) * base
            return drift.quiet_orders(
                sells + buys,
                cash=cash,
                spendable=wanted_in_holdings - (invested - parked_value),
                band_usd=band * base,
                min_trade_usd=float(self.cfg.min_trade_usd),
            )
        return sells + buys

    # ------------------------------------------------------------------ carrying out

    def _trim_buy(self, notional: float, cash: float, invested: float) -> float:
        """Shrink a buy that overshoots the cash or the pot cap by rounding or a small price drift.

        The plan is sized from prices read a moment earlier, so the last buy can come out a few
        cents over what is left. Up to 2% (at least one cent) is trimmed; a larger overshoot is
        left alone and refused by risk.check_order.
        """
        room = min(cash, float(self.cfg.pot_cap_usd) - invested)
        if room <= 0 or notional <= room:
            return notional
        if notional - room <= max(0.01, 0.02 * notional):
            return math.floor(room * 100) / 100 if room >= 0.01 else room
        return notional

    def _log_dry(self, order: dict, ref: str, when: str, note: str) -> dict:
        """Write one intended order to the activity log with dry_run true; nothing is sent."""
        price = order.get("price") or 0.0
        quantity = order.get("quantity")
        if quantity is None:
            quantity = order["notional_usd"] / price if price > 0 else 0.0
        if price > 0 and quantity > 0:
            self.ledger.record_fill(
                order["symbol"], order["side"], quantity, price, 0.0,
                f"dry-{ref}-{uuid.uuid4().hex[:12]}", ts=when, dry_run=True,
            )
        else:
            self.ledger.log(
                "order",
                f"DRY RUN (nothing traded): would {order['side']} {order['symbol']}",
                {"dry_run": True, "symbol": order["symbol"], "side": order["side"],
                 "notional_usd": order["notional_usd"], "ref_id": ref},
                ts=when,
            )
        return self._outcome(order, ref, "dry_run", note, dry_run=True)

    @staticmethod
    def _outcome(order: dict, ref: str, status: str, reason: str = "", **extra: Any) -> dict:
        result = {
            "symbol": order["symbol"],
            "side": order["side"],
            "notional_usd": order["notional_usd"],
            "quantity": order.get("quantity"),
            "ref_id": ref,
            "status": status,
            "reason": reason,
            "dry_run": False,
            "blocked_by": None,
        }
        result.update(extra)
        return result

    @staticmethod
    def _approval_void(item: dict, moment: datetime) -> str:
        """Why an approved approval may no longer be used ('' when it still may).

        It is good until the close of the next trading window that begins after it was given,
        so a yes given in the evening is used the next morning.
        """
        given = parse_ts(item["decided_at"]) if item.get("decided_at") else parse_ts(item["created_at"])
        if moment > scheduler.approval_good_until(given):
            return "its time ran out at the close of the trading window after it was given"
        return ""

    def _night_approval(self, symbol: str, side: str, notional: float, moment: datetime, now: str | None) -> dict | None:
        """1.6.0: an unused, still-good yes of the owner for this fund and side that covers at least `notional`."""
        for item in reversed(self.approvals.all(now)):
            asked = item["order"]
            if asked.get("symbol") != symbol or asked.get("side") != side:
                continue
            if item["status"] != "approved" or item["consumed"] or self._approval_void(item, moment):
                continue
            covered = asked.get("notional_usd")
            if isinstance(covered, (int, float)) and not isinstance(covered, bool) and math.isfinite(covered) \
                    and float(covered) + 0.005 >= notional:
                return item
        return None

    def _find_approval(
        self, ref: str, order: dict, notional: float, month: str, moment: datetime, now: str | None
    ) -> tuple[str | None, dict | None]:
        """The approval that settles exactly this order, as (state, approval).

        An approval covers one fund, one side and one amount (within 2% or 1 USD). state:
        'approved' (ready to consume), 'pending' (already asked), 'denied' (refused by the owner
        this month), or None (ask now). An approval that is void, or that was already consumed
        by anyone, can never release an order: only this engine's own successful consume() does.
        """
        symbol, side = order["symbol"], order["side"]
        mine = [
            item for item in reversed(self.approvals.all(now))
            if item["order"].get("symbol") == symbol and item["order"].get("side") == side
        ]

        def same_order(item: dict) -> bool:
            asked = item["order"]
            if order.get("quantity") is not None and asked.get("quantity") is not None:
                wanted, shown = float(order["quantity"]), float(asked["quantity"])
                return abs(wanted - shown) <= 0.02 * max(wanted, shown)
            return amounts_match(asked.get("notional_usd"), notional)

        for item in mine:
            if item["status"] != "approved" or item["consumed"]:
                continue
            void = self._approval_void(item, moment)
            if not void and same_order(item):
                return "approved", item
            self._void(item, void or "the order has changed since it was approved")
        for item in mine:
            if item["status"] != "pending":
                continue
            if same_order(item):
                return "pending", item
            if self.approvals.deny(item["id"], by="meowth: replaced by a new amount", now=now):
                self.ledger.log(
                    "approval", f"Approval request for {side} {symbol} was replaced: the amount has changed",
                    {"approval_id": item["id"]},
                )
        for item in mine:
            by_owner = not str(item.get("decided_by") or "").startswith("meowth:")
            if item["status"] == "denied" and by_owner and item["order"].get("month") == month:
                return "denied", item
        return None, None

    def _void(self, item: dict, why: str) -> None:
        """Make an approved approval void for good: it is used up without sending anything."""
        if self.approvals.consume(item["id"]):
            order = item["order"]
            self.ledger.log(
                "approval",
                f"Approval for {order.get('side')} {order.get('symbol')} is void ({why}); a new one is needed",
                {"approval_id": item["id"], "void": True},
            )

    def void_approvals(self, why: str, side: str | None = None) -> int:
        """Void every approved, unused approval (only those for `side` when given). Returns how many."""
        items = [
            item for item in self.approved_waiting() if side is None or item["order"].get("side") == side
        ]
        for item in items:
            self._void(item, why)
        return len(items)

    def retire_stale_approvals(self, month: str) -> int:
        """Use up approved-but-unsent approvals asked in another month (YYYY-MM).

        Called before a new monthly rebalance so that an old "yes" can never authorise a new
        order. Returns how many were retired.
        """
        retired = 0
        for item in self.approvals.all():
            if item["status"] == "approved" and not item["consumed"] and item["order"].get("month") != month:
                if self.approvals.consume(item["id"]):
                    retired += 1
                    self.ledger.log(
                        "approval",
                        f"Old approval retired unused: {item['order'].get('side')} {item['order'].get('symbol')}",
                        {"approval_id": item["id"]},
                    )
        return retired

    def approved_waiting(self) -> list[dict]:
        """Approvals the owner approved that have not been used yet."""
        return [item for item in self.approvals.all() if item["status"] == "approved" and not item["consumed"]]

    def _piece_ref(self, day: str, symbol: str, side: str) -> str:
        """The reference of today's order for this fund and side. 1.6.1: with split_orders = true, once today's
        order has FILLED the next one gets a reference of its own ('#2', '#3', ...), so a large buy can go out in
        pieces on one day. An order that is open, refused, rejected or unclear keeps its reference: nothing follows it."""
        ref = order_ref(day, symbol, side)
        if not getattr(self.cfg, "split_orders", False):
            return ref
        for number in range(2, max(2, int(self.cfg.max_orders_per_day)) + 2):
            state = self.ledger.order_state(ref)
            if self.ledger.find_fill(ref) is None and not (state and state["status"] == "filled"):
                return ref
            ref = order_ref(f"{day}#{number}", symbol, side)
        return ref

    def _off_hours(self, live: bool) -> str | None:
        """1.6.0: the session ('extended_hours' or 'all_day_hours') real orders may use right now outside
        regular hours, or None: not live, the owner has not switched extended_hours on, regular hours, or closed."""
        if not live or not getattr(self.cfg, "extended_hours", False) or self.off_hours_session is None:
            return None
        if self.market_open is not None and self.market_open():
            return None
        try:
            session = self.off_hours_session()
        except Exception:
            return None
        return session if session in ("extended_hours", "all_day_hours") else None

    def _off_hours_plan(
        self, broker: Any, plan: list[dict], session: str, day: str, when: str, open_keys: set
    ) -> tuple[list[dict], list[dict]]:
        """1.6.0: what of `plan` can be done right now outside regular hours.

        Robinhood takes only whole-share limit orders then, and only for some funds. Each planned order becomes
        a whole-share limit order at the price it can trade at now (the ask for a buy, the bid for a sell), or it
        waits for regular hours: the fund does not trade now, the quote is missing, wide or far from the last
        price, or the amount is less than one share. Returns (orders to carry on with, outcomes of those that wait).
        An order that already has an open order or was dealt with today is passed on untouched.
        """
        todo: list[dict] = []
        waits: list[dict] = []

        def wait(order: dict, reason: str) -> None:
            ref = self._piece_ref(day, order["symbol"], order["side"])
            waits.append(self._outcome(order, ref, "refused", f"waits for regular hours: {reason}", blocked_by="market_closed"))

        fresh = [
            order for order in plan
            if (order["symbol"], order["side"]) not in open_keys
            and not self._already_sent(self._piece_ref(day, order["symbol"], order["side"]))[0]
        ]
        symbols = sorted({order["symbol"] for order in fresh})
        tradable: set = set()
        books: dict = {}
        problem = ""
        if symbols:
            try:
                tradable = set(broker.off_hours_tradable(symbols))
                books = broker.quote_books(sorted(tradable)) if tradable else {}
            except Exception as exc:
                problem = f"Robinhood could not be asked what trades now ({type(exc).__name__})"
        held = self.ledger.positions()
        for order in plan:
            if order not in fresh:
                todo.append(order)
                continue
            symbol, side = order["symbol"], order["side"]
            if problem:
                wait(order, problem)
                continue
            if symbol not in tradable:
                wait(order, f"Robinhood does not trade {symbol} outside regular hours")
                continue
            book = books.get(symbol)
            if book is None:
                wait(order, f"no bid and ask for {symbol} right now")
                continue
            bid, ask, last = book["bid"], book["ask"], book["last"]
            middle = (bid + ask) / 2.0
            if ask < bid or (ask - bid) / middle > OFF_HOURS_MAX_SPREAD:
                wait(order, f"the gap between buyers and sellers of {symbol} is too wide right now "
                            f"({money(bid)} to {money(ask)})")
                continue
            known = order.get("price")
            if abs(middle / last - 1.0) > OFF_HOURS_MAX_DRIFT or (
                isinstance(known, (int, float)) and known > 0 and abs(middle / known - 1.0) > OFF_HOURS_MAX_DRIFT
            ):
                wait(order, f"the price of {symbol} right now is far from its last price")
                continue
            if side == "buy":
                limit = math.ceil(ask * 100.0 - 1e-9) / 100.0
                room = float(order["notional_usd"])
                if getattr(self.cfg, "split_orders", False) and self.cfg.max_order_usd > 0:
                    room = min(room, float(self.cfg.max_order_usd))  # 1.6.1: one piece at a time at night too
                shares = math.floor(room / limit + 1e-9)
            else:
                limit = math.floor(bid * 100.0 + 1e-9) / 100.0
                have = float(held.get(symbol, {}).get("quantity", 0.0))
                wanted = order["quantity"] if order.get("quantity") is not None else float(order["notional_usd"]) / limit
                shares = math.floor(min(float(wanted), have) + 1e-9)
            if limit <= 0 or shares < 1:
                wait(order, f"it is less than one whole share of {symbol}")
                continue
            if shares * limit < self.cfg.min_trade_usd:
                wait(order, "it is below min_trade_usd")
                continue
            todo.append(dict(
                order, quantity=float(shares), notional_usd=round(shares * limit, 2), price=limit,
                market_hours=session, limit_price=limit,
            ))
        if waits:
            self._line_once(
                f"off-hours-{day}", "rebalance",
                f"Outside regular hours: {len(todo)} order(s) can be worked on now; {len(waits)} wait for regular hours "
                "(9:30 New York time). First reason: " + waits[0]["reason"], when,
            )
        return todo, waits

    def _already_sent(self, ref: str) -> tuple[bool, str]:
        """(True, why) when today's order with this ref was already dealt with and is not sent again."""
        if self.ledger.find_fill(ref) is not None:
            return True, "already filled today"
        state = self.ledger.order_state(ref)
        status = state["status"] if state else None
        if status in _NEVER_PLACED:
            return False, ""
        if status == "rejected":
            return True, "the broker's review refused this order today: " + str(state["data"].get("note", ""))[:200]
        return True, f"already sent today (state: {status})"

    def _send(
        self, broker: Any, order: dict, ref: str, when: str, notional: float, liquidation: bool = False, **book: Any
    ) -> dict:
        """The one way an order reaches a broker: first send and re-send, rebalance and liquidation.

        Every order is checked here immediately before it goes out: market hours for real orders,
        then risk.check_order (STOP file, daily count, caps and cash with open orders reserved)
        and, for buys, the needs-attention hold. An owner-commanded liquidation is checked by
        risk.check_liquidation instead. The book entry is written before the broker is asked and
        the outcome after.
        """
        symbol, side = order["symbol"], order["side"]
        quantity = order.get("quantity")
        day = when[:10]
        live = bool(getattr(broker, "is_live", False))
        if self.halted():  # 1.4.0: before anything else, and once more right before the broker is asked
            return self._halt_refusal(order, ref, when)
        session = order.get("market_hours")  # 1.6.0: set by _off_hours_plan on a whole-share limit order
        if live and self.market_open is not None and not self.market_open():
            if liquidation or session is None or self._off_hours(live) != session:
                reason = "the stock market is closed; real orders are only sent during regular trading hours"
                if getattr(self.cfg, "extended_hours", False) and not liquidation:
                    reason = "this order waits for regular trading hours (9:30 New York time)"
                self._line_once(ref, "refused", f"Order not sent: {side} {symbol}. {reason}", when)
                return self._outcome(order, ref, "refused", reason, blocked_by="market_closed")
        elif session is not None:  # regular hours began meanwhile: nothing is sent on a stale night price
            reason = "regular hours have begun; this order is planned again as a normal order"
            return self._outcome(order, ref, "refused", reason, blocked_by="market_closed")
        if session is not None and notional + 0.005 < float(order["quantity"]) * float(order["limit_price"]):
            reason = "the amount allowed is less than these whole shares cost; it waits for regular hours"
            self._line_once(ref, "refused", f"Order not sent: {side} {symbol}. {reason}", when)
            return self._outcome(order, ref, "refused", reason, blocked_by="market_closed")
        blocked_by = None
        if liquidation:
            decision = risk.check_liquidation(symbol, notional)
        else:
            try:
                cash, invested, count = self._facts(day, exclude_ref=ref)  # a re-send replaces its own reservation
            except PriceError as exc:
                self._line_once(ref, "error", f"Order skipped: {side} {symbol} ({exc})", when)
                return self._outcome(order, ref, "error", str(exc))
            if live and self.supervised_live and side == "buy":
                cash, notional = self._bound_by_broker_cash(broker, cash, notional, when)
            decision = risk.check_order(
                symbol, side, notional,
                cfg=self.cfg, cash_usd=cash, invested_usd=invested,
                orders_today=count, stop_file_present=self.stopped(),
            )
            hold = self._buy_hold(live) if side == "buy" else ""
            if hold:
                self._line_once("hold-buys", "refused", f"No new buys: {hold}", when)
                return self._outcome(order, ref, "refused", hold, blocked_by="attention")
            if side == "buy" and self.stopped():
                blocked_by = "stop"
            elif count >= self.cfg.max_orders_per_day:
                blocked_by = "daily_limit"
        if not decision.allowed:
            reason = self._cap_hint(decision.reason)
            self._line_once(
                ref, "refused", f"Order refused: {side} {symbol} for {money(notional)}. {reason}", when,
                {"symbol": symbol, "side": side, "notional_usd": notional, "ref_id": ref, "dry_run": False},
            )
            return self._outcome(order, ref, "refused", reason, blocked_by=blocked_by)
        detail = {"symbol": symbol, "side": side, "notional_usd": notional, "quantity": quantity}
        if self.halted():  # the last look: a halt set while the checks above ran still stops this order
            return self._halt_refusal(order, ref, when)
        if live and self.supervised_live:
            book["live"] = True  # a real order: the first of these is checked before hands-free may apply
        if session is not None:
            book.update(market_hours=session, limit_price=float(order["limit_price"]))
        self.ledger.update_order(ref, "sending", ts=when, **detail, **book)
        amount = {"quantity": quantity} if quantity is not None else {"notional_usd": notional}
        if isinstance(broker, PaperBroker):
            amount["ts"] = when  # a practice fill carries the engine's clock, like the order record
        if session is not None:
            amount.update(market_hours=session, limit_price=float(order["limit_price"]))
        try:
            result = broker.submit(symbol, side, ref_id=ref, **amount)
        except ValueError as exc:  # refused before anything was placed
            self.ledger.update_order(ref, "retry", ts=when, note=str(exc)[:300])
            self.ledger.log("error", f"Order not placed: {side} {symbol} ({exc})", {**detail, "ref_id": ref}, ts=when)
            return self._outcome(order, ref, "error", str(exc))
        except Exception as exc:
            log.exception("Broker failed while sending %s %s", side, symbol)
            if self.ledger.order_state(ref)["status"] == "sending":
                self.ledger.update_order(ref, "error", ts=when, note=f"{type(exc).__name__}: {exc}"[:300])
            self.ledger.log(
                "error",
                f"Broker error while sending {side} {symbol}; it is not retried today ({type(exc).__name__})",
                {**detail, "ref_id": ref}, ts=when,
            )
            return self._outcome(order, ref, "error", f"{type(exc).__name__}: {exc}")
        status = result.get("status") if isinstance(result, dict) else None
        known = status if status in ("filled", "submitted", "uncertain", "rejected", "dry_run", "closed") else "sent"
        if self.ledger.order_state(ref)["status"] == "sending":
            self.ledger.update_order(ref, known, ts=when)
        reason = result.get("reason", "") if isinstance(result, dict) else ""
        self.ledger.log(
            "order",
            f"Order {side} {symbol} for about {money(notional)}: {known}" + (f" ({reason})" if reason else ""),
            {**detail, "ref_id": ref, "status": known, "dry_run": known == "dry_run"},
            ts=when,
        )
        if (self.ledger.order_state(ref) or {}).get("data", {}).get("waiting_in_app") and known in ("submitted", "uncertain"):
            self._tell(
                f"Meowth: the {side} order for {symbol} (about {money(notional)}) is waiting in the Robinhood app. "
                "Approve or decline it there."
            )
        return self._outcome(order, ref, known, reason, result=result)

    def _halt_refusal(self, order: dict, ref: str, when: str) -> dict:
        self._line_once(
            f"halt-{ref}", "refused", f"Order not sent: {order['side']} {order['symbol']}. {HALT_TEXT}", when,
            {"symbol": order["symbol"], "side": order["side"], "ref_id": ref, "dry_run": False},
        )
        return self._outcome(order, ref, "refused", HALT_TEXT, blocked_by="halt")

    def _bound_by_broker_cash(self, broker: Any, cash: float, notional: float, when: str) -> tuple[float, float]:
        """(cash, notional) for a real buy, never above what the broker says can be spent.

        The broker showing MORE than the books changes nothing: the books and the pot cap stand. The
        broker showing LESS (by more than a cent) makes this buy use the lower figure, and says so once
        a day. A figure that cannot be read changes nothing: the broker's own review still guards the order.
        """
        read = getattr(broker, "buying_power_usd", None)
        if not callable(read):
            return cash, notional
        try:
            power = float(read())
        except Exception as exc:
            log.warning("Buying power could not be read before a buy: %s", exc)
            return cash, notional
        self._note_buying_power(power)
        if not math.isfinite(power) or power < 0 or power + CASH_TOLERANCE_USD >= cash:
            return cash, notional
        self._line_once(
            f"cash-short-{when[:10]}", "attention",
            f"Robinhood shows {money(power)} to spend, the books show {money(cash)}: buys are sized from the lower "
            "figure. If you took money out of the account this settles by itself; if not, compare with the app",
            when, {"broker_usd": round(power, 2), "books_usd": round(cash, 2)},
        )
        spendable = math.floor(power * 100) / 100
        return power, (min(notional, spendable) if spendable >= 1.0 else notional)

    def _cap_hint(self, reason: str) -> str:
        """For a per-order-cap refusal, say which setting to change."""
        if "max_order_usd" not in reason:
            return reason
        notes = unreachable_settings(self.cfg)
        hint = notes[0] if notes else "Raise max_order_usd in config.toml if this order should go through."
        return f"{reason}. {hint}"

    # ------------------------------------------------------------------ 1.5.0: the pot as a share of what is there

    def owner_cfg(self) -> Config:
        """The owner's own settings (self.cfg may be a copy of them carrying this rebalance's pot)."""
        if self._applied_cfg is not None and self.cfg is self._applied_cfg and self._owner_cfg is not None:
            return self._owner_cfg
        return self.cfg

    def _fixed_money_limit(self, note: str) -> None:
        owner = self.owner_cfg()
        partnered = self._partnered(owner, float(owner.pot_cap_usd))
        if partnered is owner:
            self.cfg = owner
            self._owner_cfg = self._applied_cfg = None
        else:
            self._owner_cfg, self._applied_cfg, self.cfg = owner, partnered, partnered
        self.money_limit_source, self.money_limit_note = "fixed", note

    # ------------------------------------------------------------------ 1.7.1: buying power, always current

    def _note_buying_power(self, power: Any) -> None:
        """Remember a good read of the broker's buying power with the time it was made."""
        try:
            value = float(power)
        except (TypeError, ValueError):
            return
        if math.isfinite(value) and value >= 0:
            self.buying_power_seen = (value, time.time())

    def watch_buying_power(self) -> float | None:
        """Live mode: read the broker's buying power now (a read-only call) and remember it. None when not
        live, in a dry run, or when it could not be read (the last good read then keeps its older time)."""
        if self.is_dry_run() or not self._is_live_now():
            return None
        read = getattr(self.broker, "buying_power_usd", None)
        if not callable(read):
            return None
        with self._trade_lock:
            try:
                power = float(read())
            except Exception as exc:
                log.warning("Buying power could not be read: %s", exc)
                return None
        if not math.isfinite(power) or power < 0:
            return None
        self._note_buying_power(power)
        return power

    def buying_power_now(self, max_age_seconds: float = 180.0) -> tuple[float | None, float | None]:
        """(the broker's buying power, how many seconds ago it was read); (None, age or None) when the last
        good read is older than max_age_seconds or there is none."""
        seen = self.buying_power_seen
        if seen is None:
            return None, None
        age = max(0.0, time.time() - seen[1])
        return (seen[0] if age <= max_age_seconds else None), age

    # ------------------------------------------------------------------ 1.7.0: the partners' own layer

    def freeze_partner_values(self, month: str) -> None:
        """Take what Meowth has chosen for itself as this month's layer, once per month: a rebalance that goes
        out in pieces over several days is finished under the settings it began with."""
        if self._partner_month != month:
            self._partner_month = month
            self._partner_frozen = dict(self.partner_values or {})

    def _partner_pot(self, pot: float) -> float:
        """The pot under this month's own layer: never larger than `pot`. Anything invalid: `pot` as it is."""
        values = self._partner_frozen
        try:
            new_pot = float(pot)
            if "work_pot_usd" in values:
                new_pot = min(new_pot, max(0.0, float(values["work_pot_usd"])))
            scale = float(values.get("size_scale", 1.0))
            if 0.0 < scale < 1.0:
                new_pot *= scale
            new_pot = math.floor(new_pot * 100.0) / 100.0
            return new_pot if math.isfinite(new_pot) and 0.0 <= new_pot < pot else pot
        except (TypeError, ValueError):
            return pot

    def _partnered(self, owner: Config, pot: float) -> Config:
        """The owner's settings with this month's own layer on top: top_n, sma_months and core_weight as chosen;
        the pot, the per-order limit and the orders per day never ABOVE the owner's (or the account's) figure.
        `pot` is the pot before the layer. Nothing chosen, or anything invalid: the owner's settings as they are."""
        values = self._partner_frozen
        if not values:
            return owner
        try:
            changes: dict[str, Any] = {}
            for name in ("top_n", "sma_months"):
                if name in values:
                    changes[name] = int(values[name])
            if "core_weight" in values:
                changes["core_weight"] = float(values["core_weight"])
            if "work_max_order_usd" in values:
                changes["max_order_usd"] = min(float(owner.max_order_usd), max(0.0, float(values["work_max_order_usd"])))
            if "work_max_orders_per_day" in values:
                changes["max_orders_per_day"] = min(int(owner.max_orders_per_day), max(0, int(values["work_max_orders_per_day"])))
            new_pot = self._partner_pot(pot)
            if new_pot < pot:
                changes["pot_cap_usd"] = new_pot
            if not changes:
                return owner
            partnered = dataclasses.replace(owner, **changes)
            partnered.validate()
            if partnered.top_n > len(partnered.allowlist):
                raise ValueError("top_n is larger than the allow-list")
            return partnered
        except Exception as exc:
            log.warning("Meowth's own partner settings could not be used (%s): the owner's settings apply", exc)
            return owner

    def apply_money_limit(self, broker: Any, live: bool) -> str | None:
        """Set this rebalance's pot. Called once at the start of a rebalance, under the trade lock.

        Returns None when the rebalance may go on, or (1.7.3) the reason it must not: in live mode with
        pot_source "buying_power", when the broker's buying power or the fleet's share cannot be worked out,
        NOTHING is bought or sold this time (owner's choice 2026-11-24: buy nothing rather than fall back to a
        built-in figure). The rebalance is simply tried again later.

        pot_source "fixed", practice mode or a dry run: the owner's pot_cap_usd, exactly as before 1.5.0.
        pot_source "buying_power" in live mode: the money really
        in Meowth's own account (fleet_allocation.limit_for; since 1.5.1 all of it by default, or a share
        of a pool when the owner chose the mix), never more than this account holds and never more than
        the owner's ceiling. Every other limit stays in force. The per-order limit grows only as far as the largest
        single holding the rule plans for that pot, so a bigger pot can actually be invested.
        """
        owner = self.owner_cfg()
        if owner.pot_source != "buying_power":
            return self._fixed_money_limit("")
        if not live:
            return self._fixed_money_limit("practice mode or a dry run: pot_cap_usd applies")
        read = getattr(broker, "buying_power_usd", None)
        try:
            power = float(read()) if callable(read) else float("nan")
        except Exception as exc:
            log.warning("Buying power could not be read for the pot: %s", exc)
            power = float("nan")
        self._note_buying_power(power)
        if not math.isfinite(power) or power < 0:
            self._fixed_money_limit("")
            return "Robinhood's buying power could not be read, so nothing is bought or sold until it can"
        invested = 0.0
        for symbol, held in self.ledger.positions().items():
            try:
                price = self._price(symbol)
            except PriceError:
                price = held["avg_cost"]  # no quote: counted at cost
            invested += held["quantity"] * price
        capital = power + invested
        from . import fleet_allocation

        stamp = time.time()
        fleet_allocation.publish("Meowth", capital, power, "live", self.allocation_folder, stamp)
        limit, note = fleet_allocation.limit_for("Meowth", capital, stamp, self.allocation_folder)
        if limit is None:
            self._fixed_money_limit("")
            return f"the pot could not be worked out ({note}), so nothing is bought or sold until it can"
        true_owner = owner
        owner = self._partnered(true_owner, float(limit))  # 1.7.0: the month's own layer (never a larger pot or order)
        if owner is not true_owner:
            limit = self._partner_pot(float(limit))
        core = float(owner.core_weight) * limit
        slot = (1.0 - float(owner.core_weight)) * limit / owner.top_n
        largest = math.ceil((core + slot) * 100.0) / 100.0
        if getattr(owner, "split_orders", False):
            largest = float(owner.max_order_usd)  # 1.6.1: the owner's per-order limit stands; larger buys go out in pieces
        applied = dataclasses.replace(owner, pot_cap_usd=limit, max_order_usd=max(float(owner.max_order_usd), largest))
        applied.validate()
        owner = true_owner
        changed = self.money_limit_note != note
        self._owner_cfg, self._applied_cfg, self.cfg = owner, applied, applied
        self.money_limit_source, self.money_limit_note = "buying_power", note
        if changed:
            self.ledger.log("pot", f"This rebalance's pot is {note}", {"pot_usd": limit, "source": "buying_power"})

    # ------------------------------------------------------------------ 1.9.9: the plan, shown and never sent

    def preview_plan(self, now: str | None = None, left_out: tuple[str, ...] = ()) -> dict:
        """What a rebalance would do right now, with the reason for every order. NOTHING is sent.

        Owner, 2026-12-06: "please make it show the plan". The running Meowth answers this for 'Plan the
        rebalance (dry run)'. It works out the pot and the targets exactly as rebalance() does (same prices, same
        settings, same plan_rebalance), but it never calls an order method, never compares or adopts the books and
        never freezes this month's own settings: every piece of state it touches is put back afterwards.
        `left_out` = companies the price history left out this month (under the price floor or too little history).
        Returns {"ok", "message", "orders", "notes", "targets", "pot_usd"}.
        """
        with self._trade_lock:
            saved = (
                self.cfg, self._owner_cfg, self._applied_cfg, self.money_limit_source, self.money_limit_note,
                self._partner_month, dict(self._partner_frozen), getattr(self, "_unjudged", frozenset()),
            )
            try:
                return self._preview(now, tuple(left_out))
            finally:
                (self.cfg, self._owner_cfg, self._applied_cfg, self.money_limit_source, self.money_limit_note,
                 self._partner_month, self._partner_frozen, self._unjudged) = saved

    def _preview(self, now: str | None, left_out: tuple[str, ...]) -> dict:
        moment = parse_ts(now) if now is not None else utc_now()
        month = moment.isoformat()[:7]
        empty = {"ok": False, "orders": [], "notes": [], "targets": {}, "pot_usd": None}
        broker = None if self.is_dry_run() else self._order_broker()
        if not self.is_dry_run() and broker is None:
            return dict(empty, message=f"No plan: {self._why_no_broker()}")
        live = not self.is_dry_run() and bool(getattr(broker, "is_live", False))
        if self._partner_month != month:  # a new month's own layer is not frozen by a preview
            self._partner_month, self._partner_frozen = month, dict(self.partner_values or {})
        no_pot = self.apply_money_limit(broker, live)
        if no_pot:
            return dict(empty, message=f"No plan: {no_pot}")
        try:
            plan = self.plan_rebalance()
        except Exception as exc:
            return dict(empty, message=f"No plan: prices or targets could not be read ({exc})")
        weights = dict(getattr(self, "_last_weights", {}))
        ranked = getattr(self, "_last_ranked", frozenset())
        families = (self.cfg.wide_rule() or {}).get("families", {})
        held_in_family = {families.get(s, s): s for s, w in weights.items() if s != CASH and w > 0}
        stocks, floor = set(self.cfg.stocks), float(self.cfg.min_stock_price)
        threshold = float(self.cfg.approval_threshold_usd)
        orders: list[dict] = []
        for order in plan:
            symbol, weight = order["symbol"], float(order["target_weight"])
            if order["side"] == "buy":
                why = f"this month's pick: target {weight * 100:.1f}% of the pot"
            elif weight > 0:
                why = f"trimmed to this month's target of {weight * 100:.1f}% of the pot"
            elif symbol in left_out or (symbol in stocks and symbol not in ranked):
                why = (f"a company under the ${floor:.0f} price floor or without 13 months of prices: "
                       "left out of this month's ranking")
            elif symbol not in ranked:
                why = "no month-end prices for it this month: not ranked"
            elif families.get(symbol, symbol) in held_in_family and held_in_family[families.get(symbol, symbol)] != symbol:
                why = f"same bet as {held_in_family[families.get(symbol, symbol)]}, which ranks higher and is held instead"
            else:
                why = "not among this month's top picks, or below its 10-month average"
            notional = float(order["notional_usd"])
            piece = notional
            if order["side"] == "buy" and getattr(self.cfg, "split_orders", False) and float(self.cfg.max_order_usd) > 0:
                piece = min(notional, float(self.cfg.max_order_usd))  # bought in pieces of at most max_order_usd
            item = {
                "symbol": symbol, "side": order["side"], "notional_usd": round(notional, 2),
                "quantity": order.get("quantity"), "price": order.get("price"),
                "current_usd": round(float(order["current_usd"]), 2), "target_usd": round(float(order["target_usd"]), 2),
                "why": why, "needs_approval": threshold <= 0 or piece >= threshold,
            }
            orders.append(item)
        notes: list[str] = []
        hold = self._buy_hold(live)
        if hold and any(o["side"] == "buy" for o in orders):
            notes.append(f"Buys would be held back right now: {hold}")
        if self.halted():
            notes.append("Meowth is halted: nothing would be sent until the halt is lifted")
        parked = sorted(getattr(self, "_unjudged", ()) or ())
        if parked:
            notes.append("Held as they are (too new to judge): " + ", ".join(parked))
        pot = float(self.cfg.pot_cap_usd)
        targets = {s: round(w, 4) for s, w in sorted(weights.items()) if w > 0}
        return {"ok": True, "message": "", "orders": orders, "notes": notes, "targets": targets, "pot_usd": pot,
                "ranking": self._ranking()}

    def _ranking(self) -> dict | None:
        """2.2.0: every candidate's score and fate in words (ranking.py). None when it cannot be told; never raises."""
        try:
            told = ranking.explain(self._last_table, self.cfg.top_n, self.cfg.sma_months,
                                   short_ok=tuple(getattr(self.cfg, "optional_funds", ()) or ()), wide=self.cfg.wide_rule())
            told["missing"] = sorted(set(self.cfg.allowlist) - set(self._last_table))
            told["core"] = {"symbol": self.cfg.core_symbol, "weight": float(self.cfg.core_weight)}
            return told
        except Exception as exc:  # an explanation must never cost the owner the plan itself
            log.warning("The ranking could not be explained: %s", exc)
            return None

    def rebalance(self, now: str | None = None) -> list[dict]:
        """Run the planned orders through risk.check_order and send the ones that may be sent.

        Returns one dict per planned order with its status: 'dry_run', 'refused',
        'pending_approval', 'denied', 'waiting_for_sells', 'open', 'skipped', 'error', or the
        broker's status.
        """
        with self._trade_lock:
            return self._rebalance(now)

    def _rebalance(self, now: str | None) -> list[dict]:
        moment = parse_ts(now) if now is not None else utc_now()
        when = moment.isoformat(timespec="microseconds")
        day, month = when[:10], when[:7]
        dry = self.is_dry_run()
        self.last_skip = None
        broker = None if dry else self._order_broker()
        if not dry and broker is None:
            self.last_skip = self._why_no_broker()
            message = f"Rebalance skipped, no order placed: {self.last_skip}"
            self._line_once(f"paused-{day}", "error", message, when)
            return []
        if not dry and self.halted():
            return self._skip_halted(day, when)
        if not dry and self.stopped():
            self.void_approvals("Stop was pressed after it was given", side="buy")
        live = not dry and bool(getattr(broker, "is_live", False))
        if not dry:
            self._sweep_interrupted()
        if live:  # settle what can be settled, and compare the books, before anything is planned or sent
            reconcile = getattr(broker, "reconcile_open", None)
            if callable(reconcile):
                try:
                    reconcile()
                except Exception as exc:
                    log.warning("Open orders could not be reconciled: %s", exc)
            self.check_books(now)
        self.freeze_partner_values(month)  # 1.7.0: one layer of own settings per month
        no_pot = self.apply_money_limit(broker, live)  # 1.5.0: this rebalance's pot, fixed or a share of what is there
        if no_pot:  # 1.7.3: no readable buying power in live mode = no orders at all, never a built-in figure
            self.last_skip = no_pot
            self._line_once(f"pot-{day}", "error", f"Rebalance skipped, no order placed: {no_pot}", when)
            return []
        # 1.4.0: until the first real order has been checked, every real order asks and only one is on its way.
        unproven = False
        if live and self.supervised_live and not self.live_proven():
            self.check_live_proof(broker)
            if self.halted():
                return self._skip_halted(day, when)
            unproven = not self.live_proven()
        try:
            plan = self.plan_rebalance()
        except Exception as exc:
            log.warning("Rebalance skipped: %s", exc)
            self.last_skip = f"prices or targets could not be read ({exc})"
            message = f"Rebalance skipped, no order placed: {self.last_skip}"
            self._line_once(f"plan-{day}", "error", message, when, {"dry_run": dry})
            return []

        results: list[dict] = []
        positions = self.ledger.positions()
        try:
            sim_invested = self._invested(positions)[0]
        except PriceError:
            sim_invested = sum(position["cost_basis_usd"] for position in positions.values())
        sim_cash = self.ledger.cash_usd()
        base_count = self._orders_today(day)
        sent = 0
        book = [] if dry else self.ledger.open_orders()
        open_by_key = {(o["data"].get("symbol"), o["data"].get("side")): o for o in book}
        unfinished_sells = sum(self._reserved(o["data"]) for o in book if o["data"].get("side") == "sell")
        hold_buys = self._buy_hold(live)
        off_hours = self._off_hours(live)
        if off_hours is not None:  # 1.6.0: outside regular hours only whole-share limit orders go out; the rest waits
            plan, waiting = self._off_hours_plan(broker, plan, off_hours, day, when, set(open_by_key))
            results.extend(waiting)

        for order in plan:
            symbol, side = order["symbol"], order["side"]
            notional = float(order["notional_usd"])
            ref = self._piece_ref(day, symbol, side)

            if dry:
                cash, invested, count = sim_cash, sim_invested, base_count + sent
            else:
                existing = open_by_key.get((symbol, side))
                if existing is not None:
                    results.append(self._continue_open(broker, order, existing, when))
                    continue
                blocked, why = self._already_sent(ref)
                if blocked:
                    results.append(self._outcome(order, ref, "skipped", why))
                    continue
                try:
                    cash, invested, count = self._facts(day)
                except PriceError as exc:
                    self._line_once(ref, "error", f"Order skipped: {side} {symbol} ({exc})", when)
                    results.append(self._outcome(order, ref, "error", str(exc)))
                    continue
            invested = round(invested, 6)
            if side == "buy" and order.get("market_hours") is None:
                notional = self._trim_buy(notional, cash, invested)
                piece = float(self.cfg.max_order_usd)
                if getattr(self.cfg, "split_orders", False) and piece > 0 and notional > piece:
                    # 1.6.1: bought in pieces. This is one piece; the rest is planned again once it has filled.
                    notional = piece
                    order = dict(order, notional_usd=piece, piece_of_usd=float(order["notional_usd"]))

            decision = risk.check_order(
                symbol, side, notional,
                cfg=self.cfg, cash_usd=cash, invested_usd=invested,
                orders_today=count, stop_file_present=self.stopped(),
                # read fresh for every order: each approval-free order this run raises it for the next
                hands_free_usd_this_month=self.hands_free_usd(month),
            )
            facts = {"symbol": symbol, "side": side, "notional_usd": notional, "ref_id": ref, "dry_run": dry}
            if dry:
                note = decision.reason if decision.allowed else f"would be refused: {decision.reason}"
                outcome = self._log_dry({**order, "notional_usd": notional}, ref, when, note)
                outcome.update(allowed=decision.allowed, needs_approval=decision.needs_approval)
                results.append(outcome)
                if decision.allowed:
                    sent += 1
                    sim_cash += notional if side == "sell" else -notional
                    sim_invested += -notional if side == "sell" else notional
                continue

            if side == "buy" and hold_buys:
                self._line_once("hold-buys", "refused", f"No new buys: {hold_buys}", when)
                results.append(self._outcome(order, ref, "refused", hold_buys, blocked_by="attention"))
                continue
            if not decision.allowed and side == "buy" and unfinished_sells > 0:
                after_sells = risk.check_order(
                    symbol, side, notional,
                    cfg=self.cfg, cash_usd=cash + unfinished_sells, invested_usd=max(0.0, invested - unfinished_sells),
                    orders_today=count, stop_file_present=self.stopped(),
                )
                if after_sells.allowed:
                    results.append(self._outcome(
                        order, ref, "waiting_for_sells", "this buy is placed once the sells before it have finished"
                    ))
                    continue
            if not decision.allowed:
                reason = self._cap_hint(decision.reason)
                message = f"Order refused: {side} {symbol} for {money(notional)}. {reason}"
                self._line_once(ref, "refused", message, when, facts)
                blocked_by = None
                if side == "buy" and self.stopped():
                    blocked_by = "stop"
                elif count >= self.cfg.max_orders_per_day:
                    blocked_by = "daily_limit"
                results.append(self._outcome(order, ref, "refused", reason, blocked_by=blocked_by))
                continue

            approval_id = None
            if (decision.needs_approval or unproven) and order.get("market_hours") is not None:
                # 1.6.0: outside regular hours Meowth never asks a new question (the amount differs from the
                # daytime one, so asking would replace your daytime request every evening and morning). It uses
                # a yes you already gave for at least this much of this fund, or the order waits.
                given = self._night_approval(symbol, side, notional, moment, now)
                if (
                    given is None
                    or (unproven and self._first_live_order() is not None)
                    or not self.approvals.consume(given["id"])
                ):
                    results.append(self._outcome(
                        order, ref, "refused",
                        "waits for regular hours: it needs your approval, and Meowth only asks during regular hours",
                        blocked_by="market_closed",
                    ))
                    continue
                approval_id = given["id"]
            elif decision.needs_approval or unproven:
                state, approval = self._find_approval(ref, order, notional, month, moment, now)
                if state == "approved" and unproven and self._first_live_order() is not None:
                    # The approval is kept (not used up): this order goes out once the first one has been checked.
                    results.append(self._outcome(
                        order, ref, "waiting_for_check",
                        "the first real order is checked against Robinhood's list before the next one is sent",
                        approval_id=approval["id"],
                    ))
                    if side == "sell":
                        unfinished_sells += notional
                    continue
                if state == "approved":
                    # Only this call's own successful consume() releases the order.
                    if not self.approvals.consume(approval["id"]):
                        results.append(self._outcome(order, ref, "skipped", "the approval was already used"))
                        continue
                    approval_id = approval["id"]
                    approved = approval["order"].get("notional_usd")
                    if side == "buy" and isinstance(approved, (int, float)) and math.isfinite(approved):
                        notional = min(notional, float(approved))  # never more than the owner approved
                elif state == "pending":
                    results.append(self._outcome(order, ref, "pending_approval", "waiting for the owner's approval",
                                                 approval_id=approval["id"]))
                    if side == "sell":
                        unfinished_sells += notional
                    continue
                elif state == "denied":
                    results.append(self._outcome(order, ref, "denied", "the owner denied this order this month",
                                                 approval_id=approval["id"]))
                    continue
                else:
                    request = {
                        "ref_id": ref, "date": day, "month": month, "symbol": symbol, "side": side,
                        "notional_usd": round(notional, 2), "quantity": order.get("quantity"),
                        "price": order.get("price"), "why": "monthly rebalance",
                        "mode": "live" if live else "practice",
                        # 2.3.0: what the owner needs to judge it. Shown only; no rule reads these two.
                        "current_usd": round(float(order.get("current_usd") or 0.0), 2),
                        "target_usd": round(float(order.get("target_usd") or 0.0), 2),
                    }
                    approval_id = self.approvals.request(request, now=moment.isoformat())  # asked at the engine's clock
                    self.ledger.log(
                        "approval", f"Approval requested: {side} {symbol} for {money(notional)}",
                        {**facts, "approval_id": approval_id}, ts=when,
                    )
                    results.append(self._outcome(order, ref, "pending_approval", "waiting for the owner's approval",
                                                 approval_id=approval_id))
                    if side == "sell":
                        unfinished_sells += notional
                    continue

            outcome = self._send(
                broker, order, ref, when, notional, kind="rebalance", month=month, approval_id=approval_id
            )
            outcome["approval_id"] = approval_id
            results.append(outcome)
            if outcome["status"] in ("submitted", "uncertain") and side == "sell":
                unfinished_sells += notional
            if outcome["status"] not in ("error", "refused"):
                sent += 1
        if live and not all(item["status"] == "refused" for item in results):
            self.check_books(now)  # something may have gone out: compare again (nothing did when all were refused)
        return results

    def _skip_halted(self, day: str, when: str) -> list[dict]:
        self.last_skip = HALT_TEXT
        self._line_once(f"halted-{day}", "refused", f"Rebalance skipped, nothing sent: {HALT_TEXT}", when)
        return []

    def _continue_open(self, broker: Any, order: dict, existing: dict, when: str) -> dict:
        """A planned order whose fund and side already has an open order: never a second one.

        The only action ever taken is the documented idempotent retry: an order the broker has
        proven it does not hold ('not_found') is sent again under the SAME ref_id and amount.
        """
        data, ref = existing["data"], existing["ref_id"]
        resends = int(data.get("resends", 0))
        if existing["status"] == "not_found" and callable(getattr(broker, "reconcile", None)) and not data.get("waiting_in_app"):
            if resends >= MAX_RESENDS:
                return self._outcome(
                    order, ref, "open",
                    f"the broker never confirmed this order and it has been sent again {resends} times; it is not sent "
                    f"again. Check the Robinhood app first, then run ONE of: {self.settle_command(ref)}",
                )
            if data.get("resent_day") == when[:10]:
                return self._outcome(
                    order, ref, "open",
                    "the broker has no record of this order; it was sent again today and is sent once more on the next trading day",
                )
            same = dict(order, notional_usd=self._reserved(data) or order["notional_usd"], quantity=data.get("quantity"))
            outcome = self._send(
                broker, same, ref, when, float(same["notional_usd"]),
                liquidation=data.get("kind") == "liquidate", resends=resends + 1, resent_day=when[:10],
            )
            if outcome["status"] != "refused" and not outcome["reason"]:
                outcome["reason"] = "sent again under the same reference after the broker had no record of it"
            return outcome
        waiting = " Approve or decline it in the Robinhood app." if data.get("waiting_in_app") else ""
        return self._outcome(
            order, ref, "open",
            f"an earlier {data.get('side')} order for {data.get('symbol')} from {existing['first_ts'][:10]} is still "
            f"open (state: {existing['status']}); no second order is sent.{waiting}",
        )

    def liquidate(self, symbol: str | None = None) -> list[dict]:
        """Sell one held symbol, or every held symbol when None.

        Needs no approval, works while the STOP file exists and is exempt from the daily order
        count. A fund that already has an open sell order is not sold a second time. With
        dry-run on, the intended sells are only logged.
        """
        if symbol is not None and (not isinstance(symbol, str) or not symbol.strip()):
            raise ValueError("symbol must be a non-empty string or None")
        with self._trade_lock:
            return self._liquidate(symbol)

    def _liquidate(self, symbol: str | None) -> list[dict]:
        when = utc_now().isoformat(timespec="microseconds")
        dry = self.is_dry_run()
        broker = None if dry else self._order_broker()
        live = not dry and bool(getattr(broker, "is_live", False))
        if not dry and broker is not None:
            self._sweep_interrupted()
        if live and callable(getattr(broker, "reconcile_open", None)):
            try:
                broker.reconcile_open()  # settle anything open before selling
            except Exception as exc:
                log.warning("Could not reconcile open orders before liquidating: %s", exc)

        positions = self.ledger.positions()
        quantities = {name: item["quantity"] for name, item in positions.items()}
        if live and callable(getattr(broker, "broker_positions", None)):
            try:
                reported = broker.broker_positions()  # sell what the broker really holds
            except Exception as exc:
                log.warning("Broker positions could not be read; liquidating from the ledger: %s", exc)
            else:
                quantities = {name: quantity for name, quantity in reported.items() if quantity > 0}
        wanted = sorted(quantities) if symbol is None else [symbol.strip()]
        book = [] if dry else self.ledger.open_orders()
        open_sells = {o["data"].get("symbol"): o for o in book if o["data"].get("side") == "sell"}
        results: list[dict] = []

        for name in wanted:
            quantity = quantities.get(name, 0.0)
            if quantity <= 0:
                self.ledger.log(
                    "liquidate", f"Nothing to sell: {name} is not held", {"symbol": name, "dry_run": dry}, ts=when
                )
                continue
            try:
                price = self._price(name)
            except PriceError:
                price = 0.0
            cost = positions.get(name, {}).get("cost_basis_usd", 0.0)
            estimate = quantity * price if price > 0 else max(cost, 0.01)
            order = {"symbol": name, "side": "sell", "notional_usd": estimate, "quantity": quantity, "price": price}
            ref = str(uuid.uuid4())
            if dry:
                results.append(self._log_dry(order, ref, when, "liquidation (dry run)"))
                continue
            if broker is None:
                why = self._why_no_broker()
                self.ledger.log("error", f"Liquidation not sent: {why}", {"symbol": name}, ts=when)
                results.append(self._outcome(order, ref, "error", why))
                continue
            if name in open_sells:
                results.append(self._continue_open(broker, order, open_sells[name], when))
                continue
            self.ledger.log(
                "liquidate", f"Liquidating {name} on the owner's request", {"symbol": name, "ref_id": ref}, ts=when
            )
            results.append(self._send(broker, order, ref, when, estimate, liquidation=True, kind="liquidate"))
        return results

    def month_settled(self, now: str | None = None, books_fresh: bool = False) -> tuple[bool, str]:
        """(True, '') only when this month's rebalance is really finished; else (False, why not).

        Finished means: a fresh plan, made from a usable price history and readable books, is
        empty (every difference is below min_trade_usd; an order the owner denied this month
        counts as decided), no order is open, and no approval for one of this month's planned
        orders is pending or approved and unused. A skipped attempt is never "finished".
        `books_fresh` says the caller holds the trading lock and rebalance() has just compared
        the books, so the broker's positions are not read a second time.
        """
        moment = parse_ts(now) if now is not None else utc_now()
        month = moment.isoformat()[:7]
        with self._trade_lock:
            broker = self._order_broker()
            if broker is None:
                return False, self._why_no_broker()
            if getattr(broker, "is_live", False):
                if (self._books_issues if books_fresh else self.check_books(now)) is None:
                    return False, self._books_unverified or "the books could not be compared with the broker"
                if self.needs_attention():
                    return False, "Meowth needs attention"
            try:
                plan = self.plan_rebalance()
            except Exception as exc:
                return False, f"prices or targets could not be read ({exc})"
            asked = [item for item in self.approvals.all(now) if item["order"].get("month") == month]

            def key(item: dict) -> tuple:
                return item["order"].get("symbol"), item["order"].get("side")

            # An order the owner denied this month is decided, not "still to do".
            denied = {
                key(item) for item in asked
                if item["status"] == "denied" and not str(item.get("decided_by") or "").startswith("meowth:")
            }
            left = [order for order in plan if (order["symbol"], order["side"]) not in denied]
            if left:
                return False, f"{len(left)} order(s) are still to be carried out"
            if self.ledger.open_orders():
                return False, "orders are still open at the broker"
            planned = {(order["symbol"], order["side"]) for order in plan}
            waiting = [
                item for item in asked
                if item["status"] == "pending" or (item["status"] == "approved" and not item["consumed"])
            ]
            if any(key(item) in planned for item in waiting):
                return False, "an approval is still waiting"
            for item in waiting:  # for an order that is no longer planned: closed with a word, never left hanging
                if item["status"] == "approved":
                    self._void(item, "the order is no longer needed")
                elif self.approvals.deny(item["id"], by="meowth: no longer needed", now=now):
                    self.ledger.log(
                        "approval",
                        f"Approval request for {key(item)[1]} {key(item)[0]} was withdrawn: the order is no longer needed",
                        {"approval_id": item["id"]},
                    )
            return True, ""

    def _fill_fits(self, data: dict, symbol: str, quantity: float, price: float) -> tuple[bool, str]:
        """(plausible, the comparison in plain words) of a fill the owner states against the order itself."""
        ordered, amount = data.get("quantity"), self._reserved(data)
        if ordered:  # an order for a number of shares (a full exit)
            try:
                known = self._price(symbol)
            except PriceError:
                known = amount / float(ordered) if amount else 0.0  # the price the order was sized with
            fits = abs(quantity - float(ordered)) <= 0.01 * float(ordered) and known > 0 and abs(price - known) <= 0.10 * known
            return fits, (
                f"The order was for {float(ordered):g} shares and the last known price is {known:.2f} USD; "
                f"you state {quantity:g} shares at {price:g} USD."
            )
        fits = amount > 0 and abs(quantity * price - amount) <= 0.10 * amount
        return fits, f"The order was for about {money(amount)}; {quantity:g} shares at {price:g} USD is {money(quantity * price)}."

    def settle_order(
        self, ref: str, filled: bool, quantity: float | None = None, price: float | None = None,
        fee_usd: float = 0.0, confirm: bool = False, force: bool = False, undo: bool = False,
    ) -> dict:
        """The owner states what Robinhood shows for one open order: cancelled, or filled at a price.

        `ref` is the order's reference or its first characters (as listed by `orders`). Without
        `confirm` nothing is recorded; the returned text says what would be. A fill far from the
        order's own amount is refused unless `force` is given. `undo` takes the latest settlement
        of that order back (see _undo_settlement).
        """
        with self._trade_lock:
            if undo:
                return self._undo_settlement(ref, confirm)
            matches = [order for order in self.ledger.open_orders() if len(ref) >= 6 and order["ref_id"].startswith(ref)]
            if len(matches) != 1:
                raise ValueError(
                    "no open order with that reference" if not matches else "that reference fits more than one open order"
                )
            entry = matches[0]
            data, full = entry["data"], entry["ref_id"]
            symbol, side = str(data.get("symbol")), str(data.get("side"))
            fits, comparison = True, ""
            if filled:
                for name, value in (("quantity", quantity), ("price", price)):
                    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                        raise ValueError(f"--{name} must be a number above zero")
                if isinstance(fee_usd, bool) or not isinstance(fee_usd, (int, float)) or not math.isfinite(fee_usd) or fee_usd < 0:
                    raise ValueError("--fee must be a number of zero or more")
                what = f"{side} {symbol}: filled, {quantity} shares at {price} USD" + (f", fee {fee_usd} USD" if fee_usd else "")
                fits, comparison = self._fill_fits(data, symbol, float(quantity), float(price))
                comparison += " That fits the order." if fits else " That does NOT fit the order."
            else:
                what = f"{side} {symbol}: cancelled or never placed (nothing was bought or sold)"
            refused = filled and not fits and not force
            if not confirm:
                ending = (
                    "It would be refused: check the numbers, or add --force if the Robinhood app really shows them."
                    if refused else "Add --yes to record it."
                )
                return {"ok": True, "recorded": False,
                        "message": " ".join(filter(None, [f"Would record for order {full[:8]}: {what}.", comparison, ending]))}
            if refused:
                raise ValueError(f"{comparison} Check the numbers, or add --force if the Robinhood app really shows them")
            if self.is_dry_run():
                return {"ok": True, "recorded": False, "message": f"Dry run is on, so nothing was recorded for order {full[:8]} ({what})."}
            # What it was before is kept on the order, so that the settlement can be undone.
            before = "uncertain" if entry["status"] == "sending" else entry["status"]
            number = int(data.get("settlements", 0)) + 1
            if filled:
                fill_id = f"{full}/settled-{number}"  # its own id: the broker's fill for this order stays bookable
                self.ledger.record_fill(symbol, side, quantity, price, fee_usd, fill_id)
                self.ledger.update_order(
                    full, "filled", filled_quantity=quantity, price=price, note="settled by owner",
                    settled="filled", settled_from=before, settled_fill=fill_id, settlements=number,
                )
            else:
                self.ledger.update_order(
                    full, "closed", note="settled by owner: cancelled or never placed",
                    settled="cancelled", settled_from=before, settlements=number,
                )
            self.ledger.log(
                "settle", f"Order settled by owner: {what}",
                {"ref_id": full, "symbol": symbol, "side": side, "filled": filled, "quantity": quantity, "price": price,
                 "forced": bool(filled and not fits)},
            )
            issues = self.check_books()
            message = f"Recorded for order {full[:8]}: {what}."
            if issues:
                message += " The books still differ from Robinhood: " + "; ".join(issues)
            elif issues is None:
                message += " The books are compared with Robinhood the next time Meowth is connected."
            message += f" If this was a mistake, take it back with: settle --ref {full[:8]} --undo"
            return {"ok": True, "recorded": True, "message": message, "issues": issues}

    def _undo_settlement(self, ref: str, confirm: bool) -> dict:
        """Take back the latest owner settlement of one order and put the order back in the open book.

        Nothing is deleted: a fill the settlement booked gets a reversing entry, so cash, the
        position and realized profit return exactly to what they were. Refused when shares of
        that fund were sold afterwards (ledger.reverse_fill says why).
        """
        matches = [
            order for order in self.ledger.orders_book()
            if len(ref) >= 6 and order["ref_id"].startswith(ref) and order["data"].get("settled") in ("filled", "cancelled")
            and order["status"] in ("filled", "closed")
        ]
        if len(matches) != 1:
            raise ValueError(
                "no order with that reference has a settlement that can be undone" if not matches
                else "that reference fits more than one settled order"
            )
        entry = matches[0]
        data, full = entry["data"], entry["ref_id"]
        back = str(data.get("settled_from") or "uncertain")
        what = f"{data.get('side')} {data.get('symbol')}, recorded as {data['settled']}"
        if not confirm:
            return {"ok": True, "recorded": False, "message": (
                f"Would undo the settlement of order {full[:8]} ({what}) and put the order back as open "
                f"(state: {back}). Add --yes to do it."
            )}
        if self.is_dry_run():
            return {"ok": True, "recorded": False, "message": f"Dry run is on, so nothing was undone for order {full[:8]}."}
        if data["settled"] == "filled":
            self.ledger.reverse_fill(str(data.get("settled_fill")))
        self.ledger.update_order(full, back, note="settlement undone by owner", settled="undone")
        self.ledger.log(
            "settle", f"Settlement undone by owner: {what}; the order is open again (state: {back})",
            {"ref_id": full, "symbol": data.get("symbol"), "side": data.get("side"), "undone": data["settled"]},
        )
        issues = self.check_books()
        message = f"Undone for order {full[:8]}: {what}. The order is open again and can be settled again."
        if issues:
            message += " The books differ from Robinhood: " + "; ".join(issues)
        return {"ok": True, "recorded": True, "message": message, "issues": issues}

    # ------------------------------------------------------------------ reporting

    def status(self) -> dict:
        """Where things stand now. Reads only; never changes state."""
        mode, why = self.effective_mode()
        live_paused = False
        if self.live_book:
            # Real money is never shown as pretend: a live book stays "live", paused when it may not trade.
            live_paused = mode != "live" or bool(self.trading_paused_reason)
            why = self.trading_paused_reason or why
            mode = "live"
        positions = self.ledger.positions()
        cash = self.ledger.cash_usd()
        prices: dict[str, float] = {}
        stale: list[str] = []
        invested = 0.0
        for symbol, held in positions.items():
            try:
                prices[symbol] = self._price(symbol)
            except PriceError:
                prices[symbol] = held["avg_cost"]  # no quote: value the position at cost and say so
                stale.append(symbol)
            invested += held["quantity"] * prices[symbol]
        cost_basis = sum(held["cost_basis_usd"] for held in positions.values())
        invested = round(invested, 6)  # micro-dollars: drops floating-point dust
        open_orders = self.open_orders()
        status = {
            "mode": mode,
            "cash_usd": cash,
            "invested_usd": invested,
            "equity_usd": round(cash + invested, 6),
            "lifetime_income_usd": self.ledger.lifetime_income_usd(),
            "unrealized_pnl_usd": round(invested - cost_basis, 6),
            "positions": positions,
            "pending_approvals": PendingList(self.approvals.pending()),
            "stopped": self.stopped(),
            "halted": self.halted(),  # 1.4.0
            "money_limit": {  # 1.5.0: where pot_cap_usd above comes from
                "source": self.money_limit_source,
                "explanation": self.money_limit_note,
                "fixed_usd": float(self.owner_cfg().pot_cap_usd),
                "wanted_source": self.owner_cfg().pot_source,
            },
            "halt_reason": self.halt_reason(),
            "live_proof": self.live_proven(),
            "supervised_live": bool(self.supervised_live),
            "pot_cap_usd": float(self.cfg.pot_cap_usd),
            "mode_reason": why,
            "live_paused": live_paused,
            "trading_paused": self.trading_paused_reason or "",
            "dry_run": self.is_dry_run(),
            "prices": prices,
            "prices_missing": stale,
            "core_symbol": self.cfg.core_symbol,
            "core_weight": float(self.cfg.core_weight),
            "open_orders": open_orders,
            "reserved_usd": round(sum(self._reserved(o) for o in open_orders if o["side"] == "buy"), 2),
            "needs_attention": self.needs_attention(),
            "attention": self.attention_text(),
            "config_warnings": unreachable_settings(self.cfg),
        }
        if self.status_extras is not None:
            try:
                extras = self.status_extras()
            except Exception as exc:  # reporting extras must never break the status
                log.warning("Status extras failed: %s", exc)
                extras = {}
            for key, value in extras.items():
                status.setdefault(key, value)  # extras can add fields, never replace one
        return status

    def write_snapshot(self, now: str | None = None) -> bool:
        """Store today's snapshot (equity, lifetime income, benchmark). False when today has one.

        Raises PriceError when a needed price cannot be read, so the caller can try again later.
        """
        moment = parse_ts(now) if now is not None else utc_now()
        day = moment.date().isoformat()
        positions = self.ledger.positions()
        prices = {symbol: self._price(symbol) for symbol in positions}
        benchmark_price = self._price(BENCHMARK_SYMBOL)
        self.ledger.sync_benchmark(benchmark_price)
        return self.ledger.record_snapshot(
            day,
            self.ledger.equity_usd(prices),
            self.ledger.lifetime_income_usd(),
            self.ledger.benchmark_usd(benchmark_price),
            ts=moment.isoformat(timespec="seconds"),
        )

    def sync_live_cash(self, books_fresh: bool = False) -> float | None:
        """Live mode only: bring ledger cash in line with the broker's buying power.

        Money the owner moves in or out of the dedicated account shows up as a difference; it is
        recorded as a deposit or withdrawal (never as income). Nothing is recorded while any
        order is open, while the positions do not agree with the broker's, or while Meowth needs
        attention: a difference then may simply be an order Meowth cannot see yet.
        """
        if self.is_dry_run() or not self._is_live_now():
            return None
        read = getattr(self.broker, "buying_power_usd", None)
        if not callable(read):
            return None
        with self._trade_lock:
            issues = self._books_issues if books_fresh else self.check_books()  # fresh: just compared under this lock
            if self.ledger.open_orders() or issues != [] or self.needs_attention():
                return None
            try:
                buying_power = read()
            except Exception as exc:
                log.warning("Buying power could not be read: %s", exc)
                return None
            if buying_power is None or not math.isfinite(buying_power) or buying_power < 0:
                return None
            self._note_buying_power(buying_power)
            difference = round(buying_power - self.ledger.cash_usd(), 2)
            if abs(difference) < 0.01:
                return 0.0
            external_id = f"broker-cash-sync-{utc_now().strftime('%Y%m%dT%H%M%S%f')}-{uuid.uuid4().hex[:6]}"
            if difference > 0:
                stored = self.ledger.record_deposit(difference, external_id)
            else:
                stored = self.ledger.record_withdrawal(-difference, external_id)
            if stored:
                self.ledger.log(
                    "sync",
                    f"Ledger cash matched to the broker's buying power ({money(difference)} recorded as a "
                    f"{'deposit' if difference > 0 else 'withdrawal'}, not as income)",
                    {"difference_usd": difference},
                )
            return difference
