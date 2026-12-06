"""Brokers: the practice broker (pretend fills at the latest known price) and the live Robinhood adapter.

The live adapter never talks to the network itself. It is handed a `call_tool(name, args) -> dict`
function (tests pass a fake; the real one lives in mcp_client.py) and may only call the tool
names in ALLOWED_TOOLS. With DRY_RUN=1 or TRIUMVIRATE_SANDBOX=1 it refuses to send any order.

Every answer from the broker is parsed strictly, from the one place the field is expected
(the top level of the answer or directly under its "data" object). An answer that does not have
the expected shape is a failure, never a pass: nothing is placed and nothing is recorded on a guess.
"""

from __future__ import annotations

import logging
import math
import uuid
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, Decimal
from typing import Any, Callable

from .ledger import Ledger
from .util import external_actions_blocked, parse_ts

log = logging.getLogger(__name__)

ALLOWED_TOOLS = frozenset(
    {
        "get_accounts",
        "get_portfolio",
        "get_equity_positions",
        "get_equity_quotes",
        "get_equity_historicals",
        "get_equity_tradability",
        "review_equity_order",
        "place_equity_order",
        "get_equity_orders",
        "cancel_equity_order",
        "get_trade_approval_setting",
    }
)
_REF_NAMESPACE = uuid.UUID("6d656f77-7468-4f72-8465-722d72656673")
_QTY_QUANT = Decimal("0.000000001")
_SHARE_QUANT = Decimal("0.000001")  # Robinhood fractional shares: up to 6 decimal places
_FILLED_STATES = {"filled"}
_DEAD_STATES = {"cancelled", "canceled", "rejected", "failed", "voided"}
MIN_DOLLAR_ORDER = 1.0  # never send a dollar order below one dollar
MAX_PAGES = 10


class BrokerError(RuntimeError):
    """A broker call could not be completed; the message says why."""


def _finite_positive(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number, got {type(value).__name__}")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{name} must be a finite number above zero, got {value!r}")
    return number


def _validate_order(symbol: Any, side: Any, notional_usd: Any, quantity: Any) -> tuple[float | None, float | None]:
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be a non-empty string")
    if side not in ("buy", "sell"):
        raise ValueError(f"side must be 'buy' or 'sell', got {side!r}")
    if (notional_usd is None) == (quantity is None):
        raise ValueError("exactly one of notional_usd and quantity is required")
    if notional_usd is not None:
        return _finite_positive(notional_usd, "notional_usd"), None
    return None, _finite_positive(quantity, "quantity")


def order_ref(date: str, symbol: str, side: str) -> str:
    """The idempotency key of the one order allowed per (date, symbol, side): a stable UUID."""
    return str(uuid.uuid5(_REF_NAMESPACE, f"{date}|{symbol}|{side}"))


def _as_uuid(ref_id: str) -> str:
    """ref_id unchanged when it already is a UUID, else a UUID derived from it (always the same one)."""
    try:
        uuid.UUID(ref_id)
        return ref_id
    except (ValueError, AttributeError, TypeError):
        return str(uuid.uuid5(_REF_NAMESPACE, ref_id))


# --------------------------------------------------------------------------- practice


class PaperBroker:
    """Practice broker: fills at once at quote(symbol) and records the fill in the ledger."""

    is_live = False

    def __init__(self, ledger: Ledger, quote: Callable[[str], float], fee_bps: float = 0.0) -> None:
        if isinstance(fee_bps, bool) or not isinstance(fee_bps, (int, float)) or not math.isfinite(fee_bps) or fee_bps < 0:
            raise ValueError("fee_bps must be a finite number of zero or more")
        if not callable(quote):
            raise ValueError("quote must be callable")
        self.ledger = ledger
        self.quote = quote
        self.fee_bps = float(fee_bps)
        self._results: dict[str, dict] = {}

    def submit(
        self,
        symbol: str,
        side: str,
        notional_usd: float | None = None,
        quantity: float | None = None,
        ref_id: str | None = None,
        ts: str | None = None,
    ) -> dict:
        """Fill the order now. The same ref_id again returns the first result and records nothing.

        `ts` (optional) is the timestamp to record for the fill; the default is the current time.
        """
        notional, qty = _validate_order(symbol, side, notional_usd, quantity)
        symbol = symbol.strip()
        ref = ref_id if ref_id is not None else str(uuid.uuid4())
        if not isinstance(ref, str) or not ref.strip():
            raise ValueError("ref_id must be a non-empty string")
        ref = ref.strip()
        if ref in self._results:
            return dict(self._results[ref])
        earlier = self.ledger.find_fill(ref)
        if earlier is not None:
            result = {
                "ref_id": ref,
                "symbol": earlier["symbol"],
                "side": earlier["side"],
                "quantity": earlier["quantity"],
                "price": earlier["price"],
                "notional_usd": earlier["notional_usd"],
                "status": "filled",
            }
            self._results[ref] = result
            return dict(result)

        price = self.quote(symbol)
        if isinstance(price, bool) or not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0:
            raise ValueError(f"no usable quote for {symbol}: {price!r}")
        price_dec = Decimal(repr(float(price)))
        if notional is not None:
            shares = (Decimal(repr(notional)) / price_dec).quantize(_QTY_QUANT, rounding=ROUND_HALF_EVEN)
            if side == "sell":
                held = Decimal(repr(self.ledger.positions().get(symbol, {}).get("quantity", 0.0)))
                if shares > held > 0 and (shares - held) * price_dec < Decimal("0.01"):
                    shares = held  # within a cent of the whole position: sell all of it
        else:
            shares = Decimal(repr(qty)).quantize(_QTY_QUANT, rounding=ROUND_HALF_EVEN)
        if shares <= 0:
            raise ValueError("order is too small to fill")
        filled_notional = (shares * price_dec).quantize(Decimal("0.000001"), rounding=ROUND_HALF_EVEN)
        fee = float(filled_notional * Decimal(repr(self.fee_bps)) / Decimal(10000))
        self.ledger.record_fill(symbol, side, float(shares), float(price), fee, ref, ts=ts)
        result = {
            "ref_id": ref,
            "symbol": symbol,
            "side": side,
            "quantity": float(shares),
            "price": float(price),
            "notional_usd": float(filled_notional),
            "status": "filled",
        }
        self._results[ref] = result
        return dict(result)

    def positions(self) -> dict[str, dict]:
        return self.ledger.positions()

    def cash_usd(self) -> float:
        return self.ledger.cash_usd()


# --------------------------------------------------------------------------- strict answer parsing


class ShapeError(BrokerError):
    """A broker answer did not have the expected shape."""


def _number(value: Any) -> float | None:
    """A finite float from a number, a numeric string or an {'amount': ...} object, else None."""
    if isinstance(value, dict):
        return _number(value["amount"]) if "amount" in value else None
    if isinstance(value, bool) or value is None:
        return None
    if not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(str(value).strip())
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _layers(answer: Any) -> list[dict]:
    """The two places a field may sit: the answer itself and its "data" object."""
    if not isinstance(answer, dict):
        raise ShapeError(f"the answer is not an object ({type(answer).__name__})")
    layers = [answer]
    if isinstance(answer.get("data"), dict):
        layers.append(answer["data"])
    return layers


def _list_at(answer: Any, keys: tuple[str, ...], what: str) -> list:
    """The list stored under one of `keys`, at the top level or directly under "data"."""
    for layer in _layers(answer):
        for key in keys:
            if key in layer:
                if not isinstance(layer[key], list):
                    raise ShapeError(f"{what}: '{key}' is not a list")
                return layer[key]
    raise ShapeError(f"{what}: no '{keys[0]}' list in the answer")


def _next_cursor(answer: Any) -> str | None:
    for layer in _layers(answer):
        cursor = layer.get("next")
        if isinstance(cursor, str) and cursor:
            return cursor
    return None


def review_verdict(review: Any) -> tuple[bool, str, bool]:
    """(clean, reason, customer_approval_required) for a review_equity_order answer.

    Clean only when an `order_checks` key is found (top level or directly under "data") and it is
    empty (an empty list, an empty object or null), and no `alerts` list beside it is non-empty.
    Anything else is not clean. A missing `order_checks` key is never read as clean.
    """
    try:
        layers = _layers(review)
    except ShapeError as exc:
        return False, str(exc), False
    for layer in layers:
        if "order_checks" not in layer:
            continue
        checks = layer["order_checks"]
        # 1.4.0: the real service sends an OBJECT here ({"alertType": "..", ...} when it objects). A non-empty
        # object is one alert; an empty object or null says "nothing to report", like an empty list.
        if isinstance(checks, dict) and checks:
            kind = checks.get("alertType")
            name = " ".join(kind.split())[:80] if isinstance(kind, str) and kind.strip() else "unnamed alert"
            return False, f"Robinhood's review raised an alert: {name}", False
        if checks is None or checks == {}:
            checks = []
        if not isinstance(checks, list):
            return False, "order_checks is not a list", False
        if checks:
            return False, "review reported: " + "; ".join(str(item)[:160] for item in checks[:5]), False
        for beside in ("alerts", "warnings", "errors", "error"):  # anything said beside the list fails closed
            if layer.get(beside) not in (None, [], "", {}):
                return False, f"review reported {beside}: " + str(layer[beside])[:300], False
        return True, "", layer.get("customer_approval_required") is True
    return False, "the review answer has no order_checks list, so it cannot be read as clean", False


def parse_placed_order(answer: Any) -> dict | None:
    """The order record in a place_equity_order answer (it must carry an id), else None."""
    try:
        layers = _layers(answer)
    except ShapeError:
        return None
    candidates = list(layers)
    for layer in layers:
        if isinstance(layer.get("order"), dict):
            candidates.append(layer["order"])
    for record in candidates:
        if isinstance(record.get("id"), str) and record["id"].strip():
            return record
    return None


def parse_orders(answer: Any) -> list[dict]:
    """The `orders` list of a get_equity_orders answer; every entry must be an object."""
    orders = _list_at(answer, ("orders",), "get_equity_orders")
    if not all(isinstance(order, dict) for order in orders):
        raise ShapeError("get_equity_orders: an order entry is not an object")
    return orders


def parse_accounts(answer: Any) -> list[dict]:
    """Account records of a get_accounts answer; each must carry account_number and agentic_allowed."""
    accounts = _list_at(answer, ("accounts", "results"), "get_accounts")
    for account in accounts:
        if not isinstance(account, dict) or not isinstance(account.get("account_number"), str):
            raise ShapeError("get_accounts: an account record has no account_number")
        if not isinstance(account.get("agentic_allowed"), bool):
            raise ShapeError("get_accounts: an account record has no agentic_allowed flag")
    return accounts


def parse_buying_power(answer: Any) -> float:
    """buying_power of a get_portfolio answer (top level or directly under "data")."""
    for layer in _layers(answer):
        if "buying_power" in layer:
            raw = layer["buying_power"]
            if isinstance(raw, dict) and "amount" not in raw:
                # 1.3.2: the real service answers with an object, {"buying_power": "..", "unleveraged_buying_power":
                # ".."}. Meowth never borrows, so it counts the unleveraged (cash-only) figure, and never more than
                # the plain one. A figure that is present but unreadable is an error, not a reason to use the other.
                found = [_number(raw[name]) for name in ("unleveraged_buying_power", "buying_power") if name in raw]
                value = None if not found or any(item is None for item in found) else min(found)
            else:
                value = _number(raw)
            if value is None or value < 0:
                raise ShapeError("get_portfolio: buying_power is not a usable number")
            return value
    raise ShapeError("get_portfolio: no buying_power in the answer")


def parse_positions(answer: Any) -> dict[str, float]:
    """{symbol: quantity} of one get_equity_positions page; every entry must have both."""
    held: dict[str, float] = {}
    for record in _list_at(answer, ("positions", "results"), "get_equity_positions"):
        symbol = record.get("symbol") if isinstance(record, dict) else None
        quantity = _number(record.get("quantity")) if isinstance(record, dict) else None
        if not isinstance(symbol, str) or not symbol or quantity is None or quantity < 0:
            raise ShapeError("get_equity_positions: a position has no symbol or no quantity")
        if quantity > 0:
            held[symbol] = held.get(symbol, 0.0) + quantity
    return held


def parse_quotes(answer: Any) -> dict[str, float]:
    """{symbol: last trade price} from get_equity_quotes (`data.results[].quote`).

    A symbol that has not traded, is not active or has no positive price is left out.
    """
    prices: dict[str, float] = {}
    for entry in _list_at(answer, ("results",), "get_equity_quotes"):
        quote = entry.get("quote") if isinstance(entry, dict) else None
        if not isinstance(quote, dict) or not isinstance(quote.get("symbol"), str):
            raise ShapeError("get_equity_quotes: a result has no quote with a symbol")
        price = _number(quote.get("last_trade_price"))
        usable = quote.get("has_traded", True) is not False and quote.get("state", "active") == "active"
        if usable and price is not None and price > 0:
            prices[quote["symbol"]] = price
    return prices


def parse_quote_books(answer: Any) -> dict[str, dict]:
    """1.6.0: {symbol: {"bid", "ask", "last"}} from get_equity_quotes, for limit orders outside regular hours.

    `last` is the newer of the regular-hours and the outside-hours last trade. A symbol that has not traded,
    is not active, or lacks a positive bid, ask or last price is left out (so it is never traded on a guess).
    """
    books: dict[str, dict] = {}
    for entry in _list_at(answer, ("results",), "get_equity_quotes"):
        quote = entry.get("quote") if isinstance(entry, dict) else None
        if not isinstance(quote, dict) or not isinstance(quote.get("symbol"), str):
            raise ShapeError("get_equity_quotes: a result has no quote with a symbol")
        if quote.get("has_traded", True) is False or quote.get("state", "active") != "active":
            continue
        bid, ask = _number(quote.get("bid_price")), _number(quote.get("ask_price"))
        last = _number(quote.get("last_trade_price"))
        other = _number(quote.get("last_non_reg_trade_price"))
        if other is not None and other > 0:
            try:
                newer = parse_ts(quote["venue_last_non_reg_trade_time"]) >= parse_ts(quote["venue_last_trade_time"])
            except (KeyError, TypeError, ValueError):
                newer = False
            if newer or last is None or last <= 0:
                last = other
        if all(value is not None and value > 0 for value in (bid, ask, last)):
            books[quote["symbol"]] = {"bid": bid, "ask": ask, "last": last}
    return books


def parse_off_hours_tradable(answer: Any) -> set[str]:
    """1.6.0: symbols get_equity_tradability marks tradable outside regular hours (all_day_tradability)."""
    found: set[str] = set()
    for entry in _list_at(answer, ("results",), "get_equity_tradability"):
        if not isinstance(entry, dict) or not isinstance(entry.get("symbol"), str):
            raise ShapeError("get_equity_tradability: a result has no symbol")
        if (
            entry.get("tradeable") is True
            and entry.get("state") == "active"
            and entry.get("all_day_tradability") == "tradable"
        ):
            found.add(entry["symbol"])
    return found


OFF_HOURS_VALUES = ("extended_hours", "all_day_hours")


def parse_month_bars(answer: Any) -> dict[str, list[tuple[str, float]]]:
    """{symbol: [(YYYY-MM, close), ...]} from get_equity_historicals with interval "month".

    Bars are labelled by their left edge in UTC (the bar beginning 2026-10-01T00:00:00Z is October).
    Interpolated bars and bars that do not begin on the first of a month are ignored.
    """
    result: dict[str, list[tuple[str, float]]] = {}
    for entry in _list_at(answer, ("results",), "get_equity_historicals"):
        if not isinstance(entry, dict) or not isinstance(entry.get("symbol"), str) or not isinstance(entry.get("bars"), list):
            raise ShapeError("get_equity_historicals: a result has no symbol or no bars list")
        if entry.get("interval", "month") != "month":
            raise ShapeError("get_equity_historicals: the bars are not monthly")
        months: dict[str, float] = {}
        for bar in entry["bars"]:
            if not isinstance(bar, dict) or bar.get("interpolated") is True:
                continue
            begins = bar.get("begins_at")
            close = _number(bar.get("close_price"))
            if not isinstance(begins, str) or close is None or close <= 0:
                raise ShapeError("get_equity_historicals: a bar has no begins_at or close_price")
            try:
                start = parse_ts(begins)
            except ValueError as exc:
                raise ShapeError(f"get_equity_historicals: unreadable begins_at {begins!r}") from exc
            if start.day != 1 or (start.hour, start.minute) != (0, 0):
                continue
            months[start.strftime("%Y-%m")] = close
        result[entry["symbol"]] = sorted(months.items())
    return result


def _order_state(order: dict) -> str:
    return str(order.get("state", "")).strip().lower()


def _order_fill(order: dict) -> tuple[float, float, float] | None:
    """(executed quantity, average price, fees) of an order, or None when it has none we can read."""
    quantity = _number(order.get("cumulative_quantity"))
    price = _number(order.get("average_price"))
    if quantity is None or price is None or quantity <= 0 or price <= 0:
        return None
    fees = _number(order.get("fees"))
    return quantity, price, fees if fees is not None and fees >= 0 else 0.0


# --------------------------------------------------------------------------- market data (read-only)


HISTORY_BATCH = 50  # 1.9.0: symbols per monthly-bars request (was 10); 16 months each, far below the bar limit


class MarketData:
    """Quotes and monthly bars over the injected tool function. Needs no account."""

    def __init__(self, call_tool: Callable[[str, dict], dict]) -> None:
        if not callable(call_tool):
            raise ValueError("call_tool must be callable")
        self._call_tool = call_tool

    def _call(self, name: str, args: dict) -> Any:
        if name not in ALLOWED_TOOLS:
            raise PermissionError(f"tool {name!r} is not on Meowth's allow-list")
        return self._call_tool(name, dict(args))

    def quotes(self, symbols: list[str]) -> dict[str, float]:
        """Latest price per symbol; symbols without a usable quote are left out."""
        prices: dict[str, float] = {}
        wanted = list(dict.fromkeys(symbols))
        for offset in range(0, len(wanted), 20):
            batch = wanted[offset : offset + 20]
            found = parse_quotes(self._call("get_equity_quotes", {"symbols": batch}))
            prices.update({symbol: price for symbol, price in found.items() if symbol in batch})
        return prices

    def monthly_closes(self, symbols: list[str], start_time: str) -> dict[str, list[tuple[str, float]]]:
        """Completed monthly bars per symbol as (YYYY-MM, close), oldest first (split-adjusted)."""
        result: dict[str, list[tuple[str, float]]] = {}
        wanted = list(dict.fromkeys(symbols))
        for offset in range(0, len(wanted), HISTORY_BATCH):
            batch = wanted[offset : offset + HISTORY_BATCH]
            answer = self._call(
                "get_equity_historicals", {"symbols": batch, "start_time": start_time, "interval": "month"}
            )
            result.update({symbol: bars for symbol, bars in parse_month_bars(answer).items() if symbol in batch})
        return result


# --------------------------------------------------------------------------- live


class RobinhoodBroker:
    """Live adapter over an injected MCP tool-calling function.

    Every order it sends is kept in the ledger's open-order book (ledger.update_order) under its
    ref_id: `uncertain` is written before the place call, `submitted` once the broker has answered
    with an order id, `filled` or `closed` when the broker reports the order finished.
    """

    is_live = True

    def __init__(self, call_tool: Callable[[str, dict], dict], account_number: str, ledger: Ledger) -> None:
        if not callable(call_tool):
            raise ValueError("call_tool must be callable")
        if not isinstance(account_number, str) or not account_number.strip():
            raise ValueError("account_number must be a non-empty string")
        self._call_tool = call_tool
        self.account_number = account_number.strip()
        self.ledger = ledger
        self.market = MarketData(self._call)

    # ------------------------------------------------------------------ plumbing

    def _call(self, name: str, args: dict) -> Any:
        """The only way out to the broker: allow-listed tool names, nothing else."""
        if name not in ALLOWED_TOOLS:
            raise PermissionError(f"tool {name!r} is not on Meowth's allow-list")
        return self._call_tool(name, dict(args))

    @staticmethod
    def _result(ref: str, broker_ref: str, symbol: str, side: str, status: str, **extra: Any) -> dict:
        result = {
            "ref_id": ref,
            "broker_ref_id": broker_ref,
            "symbol": symbol,
            "side": side,
            "quantity": None,
            "price": None,
            "notional_usd": None,
            "status": status,
        }
        result.update(extra)
        return result

    def _from_book(self, ref: str, broker_ref: str, known: dict, reason: str = "") -> dict:
        data = known["data"]
        return self._result(
            ref, broker_ref, data.get("symbol", ""), data.get("side", ""), known["status"],
            quantity=data.get("filled_quantity", data.get("quantity")), price=data.get("price"),
            notional_usd=data.get("notional_usd"), order_id=data.get("order_id"), reason=reason or data.get("note", ""),
        )

    # ------------------------------------------------------------------ orders

    def submit(
        self,
        symbol: str,
        side: str,
        notional_usd: float | None = None,
        quantity: float | None = None,
        ref_id: str | None = None,
        market_hours: str | None = None,
        limit_price: float | None = None,
    ) -> dict:
        """Review, then place, one market order for regular hours.

        1.6.0: with `market_hours` ('extended_hours' or 'all_day_hours') and `limit_price` it is instead a
        whole-share limit order, good for the day, for that session: Robinhood takes nothing else outside
        regular hours. `quantity` must then be a whole number of shares and `notional_usd` must be left out.

        Status: 'dry_run' (nothing called), 'rejected' (the review did not come back clean, or
        failed; nothing placed), 'uncertain' (placing raised or gave no order id; reconcile(ref_id)
        must look the order up before any retry), 'submitted' (acknowledged, still open),
        'filled', or 'closed' (cancelled, rejected or failed at the broker).
        """
        notional, qty = _validate_order(symbol, side, notional_usd, quantity)
        symbol = symbol.strip()
        ref = ref_id if ref_id is not None else str(uuid.uuid4())
        if not isinstance(ref, str) or not ref.strip():
            raise ValueError("ref_id must be a non-empty string")
        ref = ref.strip()
        broker_ref = _as_uuid(ref)
        if (market_hours is None) != (limit_price is None):
            raise ValueError("market_hours and limit_price are given together or not at all")
        limit = None
        if market_hours is not None:
            if market_hours not in OFF_HOURS_VALUES:
                raise ValueError(f"market_hours must be one of {OFF_HOURS_VALUES}, got {market_hours!r}")
            if qty is None or qty != int(qty) or qty < 1:
                raise ValueError("an order outside regular hours needs a whole number of shares (at least 1)")
            limit = Decimal(repr(_finite_positive(limit_price, "limit_price"))).quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
            if limit <= 0:
                raise ValueError("limit_price is too small to send")
        amounts = {"quantity": qty, "notional_usd": notional}
        if limit is not None:  # the book keeps the dollars this order can cost, like every other order
            amounts["notional_usd"] = float(limit) * qty

        if external_actions_blocked():
            log.info("DRY RUN: not sending %s %s to the broker (DRY_RUN or TRIUMVIRATE_SANDBOX is set)", side, symbol)
            self.ledger.log(
                "order",
                f"DRY RUN (nothing sent): would {side} {symbol}",
                {"dry_run": True, "symbol": symbol, "side": side, "ref_id": ref, **amounts},
            )
            return self._result(ref, broker_ref, symbol, side, "dry_run", **amounts)

        known = self.ledger.order_state(broker_ref)
        status = known["status"] if known else None
        if status == "uncertain":
            return self._from_book(
                ref, broker_ref, known, "an earlier attempt has an unknown outcome; reconcile() must run before a retry"
            )
        if status in ("submitted", "filled", "closed"):
            return self._from_book(ref, broker_ref, known, "this ref_id was already sent; it is not sent twice")

        args: dict[str, Any] = {
            "account_number": self.account_number,
            "symbol": symbol,
            "side": side,
            "type": "market",
            "market_hours": "regular_hours",
        }
        if limit is not None:
            args.update(type="limit", market_hours=market_hours, limit_price=format(limit, "f"),
                        quantity=str(int(qty)), time_in_force="gfd")
        elif notional is not None:
            if notional < MIN_DOLLAR_ORDER:
                raise ValueError(f"a dollar order must be at least {MIN_DOLLAR_ORDER:.2f} USD, got {notional:.2f}")
            args["dollar_amount"] = format(Decimal(repr(notional)).quantize(Decimal("0.01"), rounding=ROUND_DOWN), "f")
        else:
            shares = Decimal(repr(qty)).quantize(_SHARE_QUANT, rounding=ROUND_DOWN)
            if shares <= 0:
                raise ValueError("quantity is too small to send")
            args["quantity"] = format(shares.normalize(), "f")

        try:
            review = self._call("review_equity_order", args)
        except Exception as exc:  # nothing was placed, so this is a clean refusal
            clean, reason, app_approval = False, f"review_equity_order failed: {type(exc).__name__}: {exc}", False
        else:
            clean, reason, app_approval = review_verdict(review)
        if not clean:
            self.ledger.update_order(broker_ref, "rejected", symbol=symbol, side=side, **amounts, note=reason[:300])
            self.ledger.log(
                "order", f"Order not placed: {side} {symbol}. {reason}", {"symbol": symbol, "side": side, "ref_id": ref}
            )
            return self._result(ref, broker_ref, symbol, side, "rejected", **amounts, reason=reason)

        # Written before the call: if the process dies mid-call the order still reads as uncertain.
        self.ledger.update_order(
            broker_ref, "uncertain", symbol=symbol, side=side, client_ref=ref, **amounts,
            note="placing", waiting_in_app=app_approval,
        )
        try:
            placed = self._call("place_equity_order", {**args, "ref_id": broker_ref})
        except Exception as exc:
            reason = f"place_equity_order raised {type(exc).__name__}: {exc}"
            self.ledger.update_order(broker_ref, "uncertain", note=reason[:300])
            self.ledger.log(
                "order",
                f"Outcome unknown for {side} {symbol}; it will be looked up before any retry",
                {"symbol": symbol, "side": side, "ref_id": ref},
            )
            return self._result(ref, broker_ref, symbol, side, "uncertain", **amounts, reason=reason)

        order = parse_placed_order(placed)
        if order is None:
            reason = "the broker answered without an order id, so the order cannot be followed by id"
            self.ledger.update_order(broker_ref, "uncertain", note=reason)
            self.ledger.log(
                "order", f"Outcome unknown for {side} {symbol}: {reason}", {"symbol": symbol, "side": side, "ref_id": ref}
            )
            return self._result(ref, broker_ref, symbol, side, "uncertain", **amounts, reason=reason)
        return self._settle(ref, broker_ref, symbol, side, order)

    def _settle(self, ref: str, broker_ref: str, symbol: str, side: str, order: dict) -> dict:
        """Turn the broker's order record into our state: filled, closed, or still open."""
        state = _order_state(order)
        order_id = order["id"]
        fields: dict[str, Any] = {"symbol": symbol, "side": side, "order_id": order_id, "broker_state": state}
        if state not in _FILLED_STATES and state not in _DEAD_STATES:
            known = self.ledger.update_order(broker_ref, "submitted", **fields, note="")
            return self._from_book(ref, broker_ref, known)

        fill = _order_fill(order)
        if state in _FILLED_STATES and fill is None:
            note = "filled at the broker but the fill details could not be read; the order stays open"
            log.error("Order %s: %s", broker_ref, note)
            known = self.ledger.update_order(broker_ref, "submitted", **fields, note=note)
            return self._from_book(ref, broker_ref, known, note)

        status = "filled" if state in _FILLED_STATES else "closed"
        if fill is None:
            known = self.ledger.update_order(broker_ref, status, **fields, note=f"broker state: {state}")
            return self._from_book(ref, broker_ref, known)
        quantity, price, fees = fill
        when = order.get("last_transaction_at") or order.get("updated_at")
        try:
            ts = parse_ts(when).isoformat() if isinstance(when, str) else None
        except ValueError:
            ts = None
        try:
            self.ledger.record_fill(symbol, side, quantity, price, fees, broker_ref, ts=ts)
        except ValueError as exc:
            if side == "buy":
                # From 1.3.0: a buy the ledger refused is never marked filled. It stays an open order
                # (its money stays set aside, `settle` can still reach it) until the books can take it.
                note = f"filled at the broker but not yet in the books: {exc}"[:300]
                first_time = not any(
                    entry["ref_id"] == broker_ref and entry["data"].get("note") == note
                    for entry in self.ledger.orders_book()
                )
                known = self.ledger.update_order(broker_ref, "submitted", **fields, note=note)
                if first_time:  # reconcile looks again every minute: say it once, not every time
                    log.error("Fill of %s could not be recorded in the ledger: %s", broker_ref, exc)
                    self.ledger.log(
                        "attention",
                        f"A buy of {symbol} filled at the broker but does not fit the ledger: {exc}. "
                        "The order stays open; compare with the Robinhood app, then use `settle`.",
                        {"symbol": symbol, "side": side, "ref_id": ref},
                    )
                return self._from_book(ref, broker_ref, known, note)
            log.error("Fill of %s could not be recorded in the ledger: %s", broker_ref, exc)
            self.ledger.log(
                "attention",
                f"A {side} of {symbol} filled at the broker but does not fit the ledger: {exc}",
                {"symbol": symbol, "side": side, "ref_id": ref},
            )
        known = self.ledger.update_order(
            broker_ref, status, **fields, filled_quantity=quantity, price=price, filled_usd=quantity * price,
            note="" if status == "filled" else f"broker state: {state}",
        )
        return self._result(
            ref, broker_ref, symbol, side, status,
            quantity=quantity, price=price, notional_usd=quantity * price, order_id=order_id,
            reason=known["data"].get("note", ""),
        )

    def _order_id_taken(self, order_id: str, broker_ref: str) -> bool:
        """True when another ref in the book already owns this broker order."""
        return any(
            entry["data"].get("order_id") == order_id and entry["ref_id"] != broker_ref
            for entry in self.ledger.orders_book()
        )

    def _list_orders(self, query: dict) -> list[dict]:
        """Every page of a get_equity_orders listing (bounded); raises when it cannot be read whole."""
        orders: list[dict] = []
        cursor: str | None = None
        for _page in range(MAX_PAGES):
            answer = self._call("get_equity_orders", {**query, **({"cursor": cursor} if cursor else {})})
            orders.extend(parse_orders(answer))
            cursor = _next_cursor(answer)
            if cursor is None:
                return orders
        raise ShapeError("get_equity_orders: too many pages to read the whole list")

    def reconcile(self, ref_id: str) -> dict:
        """Ask the broker (get_equity_orders) what became of an order and record the answer.

        An order the broker acknowledged is looked up by its order id and is never downgraded: if
        the look-up fails or shows nothing, it simply stays open. An order whose place call raised
        has no order id; it is searched by exact ref_id in the orders created since it was first
        sent. Only when that listing was read completely and holds no such order does the status
        become 'not_found', which lets submit() send the SAME ref_id again. Nothing is ever
        matched by symbol, side or time.
        """
        if not isinstance(ref_id, str) or not ref_id.strip():
            raise ValueError("ref_id must be a non-empty string")
        ref = ref_id.strip()
        broker_ref = _as_uuid(ref)
        book = next((entry for entry in self.ledger.orders_book() if entry["ref_id"] == broker_ref), None)
        if book is None:
            # Nothing was ever sent under this ref; the query is still made so the caller learns the truth.
            try:
                orders = self._list_orders({"account_number": self.account_number})
            except Exception as exc:
                return self._result(ref, broker_ref, "", "", "uncertain", reason=f"get_equity_orders failed: {exc}")
            match = next((order for order in orders if order.get("ref_id") == broker_ref), None)
            if match is None or not isinstance(match.get("id"), str):
                return self._result(ref, broker_ref, "", "", "not_found", reason="the broker has no order with this ref_id")
            symbol, side = str(match.get("symbol", "")), str(match.get("side", "")).lower()
            if not symbol or side not in ("buy", "sell") or self._order_id_taken(match["id"], broker_ref):
                return self._result(ref, broker_ref, symbol, side, "uncertain", reason="the broker's order record is incomplete")
            return self._settle(ref, broker_ref, symbol, side, match)

        data = book["data"]
        symbol, side = data.get("symbol", ""), data.get("side", "")
        if book["status"] not in ("submitted", "uncertain", "sending", "not_found"):
            return self._from_book(ref, broker_ref, book)

        order_id = data.get("order_id")
        if order_id:
            try:
                orders = self._list_orders({"account_number": self.account_number, "order_id": order_id})
            except Exception as exc:
                log.warning("Order %s could not be looked up: %s: %s", broker_ref, type(exc).__name__, exc)
                return self._from_book(ref, broker_ref, book, f"look-up failed ({type(exc).__name__}); the order stays open")
            match = next((order for order in orders if order.get("id") == order_id), None)
            if match is None:
                return self._from_book(ref, broker_ref, book, "the broker's answer did not show the order; it stays open")
            return self._settle(ref, broker_ref, symbol, side, match)

        # No order id: the place call raised (or was never reached). Exact ref_id match only.
        try:
            orders = self._list_orders({"account_number": self.account_number, "created_at_gte": book["first_ts"][:10]})
        except Exception as exc:
            reason = f"get_equity_orders failed: {type(exc).__name__}: {exc}"
            log.warning("Could not reconcile %s: %s", broker_ref, reason)
            return self._from_book(ref, broker_ref, book, reason) if book["status"] != "sending" else self._result(
                ref, broker_ref, symbol, side, "uncertain", reason=reason
            )
        match = next((order for order in orders if order.get("ref_id") == broker_ref), None)
        if match is not None and isinstance(match.get("id"), str) and match["id"]:
            if self._order_id_taken(match["id"], broker_ref):
                return self._from_book(ref, broker_ref, book, "the matching broker order already belongs to another order")
            return self._settle(ref, broker_ref, symbol, side, match)
        if data.get("waiting_in_app"):
            # Sent to the owner for approval in the Robinhood app: it is held open and never sent again.
            return self._from_book(ref, broker_ref, book, "waiting for you to approve or decline it in the Robinhood app")
        known = self.ledger.update_order(
            broker_ref, "not_found", note="not in the broker's order list; the same ref_id may be sent again"
        )
        return self._from_book(ref, broker_ref, known)

    def reconcile_open(self) -> list[dict]:
        """Reconcile every order that is submitted or uncertain."""
        return [
            self.reconcile(order["ref_id"])
            for order in self.ledger.open_orders()
            if order["status"] in ("submitted", "uncertain")
        ]

    # ------------------------------------------------------------------ read-only helpers

    def agentic_allowed(self) -> tuple[bool, str]:
        """(True, '') only when get_accounts lists this exact account with agentic_allowed true."""
        try:
            accounts = parse_accounts(self._call("get_accounts", {}))
        except Exception as exc:
            return False, f"get_accounts could not be read: {type(exc).__name__}: {exc}"
        for account in accounts:
            if account["account_number"] == self.account_number:
                if account["agentic_allowed"] is True:
                    return True, ""
                return False, "the configured account is not marked agentic_allowed by Robinhood"
        return False, "the configured account number was not found in get_accounts"

    def quotes(self, symbols: list[str]) -> dict[str, float]:
        return self.market.quotes(symbols)

    def quote_books(self, symbols: list[str]) -> dict[str, dict]:
        """1.6.0: bid, ask and newest last trade per symbol (symbols without all three are left out)."""
        books: dict[str, dict] = {}
        wanted = list(dict.fromkeys(symbols))
        for offset in range(0, len(wanted), 20):
            batch = wanted[offset : offset + 20]
            found = parse_quote_books(self._call("get_equity_quotes", {"symbols": batch}))
            books.update({symbol: book for symbol, book in found.items() if symbol in batch})
        return books

    def off_hours_tradable(self, symbols: list[str]) -> set[str]:
        """1.6.0: which of `symbols` Robinhood trades outside regular hours in this account."""
        found: set[str] = set()
        wanted = list(dict.fromkeys(symbols))
        for offset in range(0, len(wanted), 20):
            batch = wanted[offset : offset + 20]
            answer = self._call("get_equity_tradability", {"account_number": self.account_number, "symbols": batch})
            found |= {symbol for symbol in parse_off_hours_tradable(answer) if symbol in batch}
        return found

    def quote(self, symbol: str) -> float:
        prices = self.quotes([symbol])
        if symbol not in prices:
            raise BrokerError(f"no usable quote for {symbol}")
        return prices[symbol]

    def monthly_closes(self, symbols: list[str], start_time: str) -> dict[str, list[tuple[str, float]]]:
        return self.market.monthly_closes(symbols, start_time)

    def buying_power_usd(self) -> float:
        """Buying power from get_portfolio; raises when the answer has none where it is expected."""
        return parse_buying_power(self._call("get_portfolio", {"account_number": self.account_number}))

    def broker_positions(self) -> dict[str, float]:
        """Quantity per symbol as the broker reports it (every page); raises when unreadable."""
        held: dict[str, float] = {}
        cursor: str | None = None
        for _page in range(MAX_PAGES):
            query = {"account_number": self.account_number, **({"cursor": cursor} if cursor else {})}
            answer = self._call("get_equity_positions", query)
            for symbol, quantity in parse_positions(answer).items():
                held[symbol] = held.get(symbol, 0.0) + quantity
            cursor = _next_cursor(answer)
            if cursor is None:
                return held
        raise ShapeError("get_equity_positions: too many pages to read all positions")

    def all_orders(self) -> list[dict]:
        """Every order the broker lists for the account, all pages (read-only). 1.4.0: for the first-order check."""
        return self._list_orders({"account_number": self.account_number})

    def recent_orders(self) -> list[dict]:
        """The first page of the order list (used by `doctor --broker` to check its shape)."""
        return parse_orders(self._call("get_equity_orders", {"account_number": self.account_number}))

    def trade_approval_setting(self) -> Any:
        return self._call("get_trade_approval_setting", {"account_number": self.account_number})

    def positions(self) -> dict[str, dict]:
        return self.ledger.positions()

    def cash_usd(self) -> float:
        return self.ledger.cash_usd()
