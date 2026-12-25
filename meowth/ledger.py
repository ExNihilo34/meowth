"""Append-only SQLite ledger.

Money is stored as integer micro-dollars and quantities as decimal strings. Every table has
triggers that abort UPDATE and DELETE, so history can only grow. The database runs in WAL mode
with synchronous=FULL; every write is one transaction. Schema changes must be additive.

Definitions (average-cost method):
  * a buy lowers cash by quantity*price + fee and adds the same amount to the position's cost basis;
  * a sell raises cash by quantity*price - fee, removes cost basis in proportion to the quantity
    sold, and realizes (quantity*price - fee) - removed cost basis;
  * lifetime income = realized profit and loss + dividends; deposits and withdrawals never count.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Any

from .util import MICRO, decimal_to_micro, finite_number, from_micro, parse_ts, to_decimal, to_micro, utc_now


SIDES = ("buy", "sell")
SERIES_METRICS = ("equity", "income", "benchmark")
# An order is open until it is filled, closed at the broker, or proven never placed.
OPEN_ORDER_STATES = ("sending", "submitted", "uncertain", "not_found")
_QTY_QUANT = Decimal("0.000000001")
_QTY_TOLERANCE = Decimal("0.000000001")
_APPEND_ONLY_TABLES = ("entries", "activity", "snapshots", "benchmark_lots", "order_events")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    external_id TEXT NOT NULL,
    dry_run INTEGER NOT NULL DEFAULT 0,
    symbol TEXT,
    side TEXT,
    quantity TEXT,
    price_micro INTEGER,
    amount_micro INTEGER NOT NULL,
    fee_micro INTEGER NOT NULL DEFAULT 0,
    realized_micro INTEGER NOT NULL DEFAULT 0,
    UNIQUE (kind, external_id, dry_run)
);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    message TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS activity_ts ON activity (ts);
CREATE TABLE IF NOT EXISTS snapshots (
    day TEXT PRIMARY KEY,
    ts TEXT NOT NULL,
    equity_micro INTEGER NOT NULL,
    income_micro INTEGER NOT NULL,
    benchmark_micro INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS benchmark_lots (
    entry_id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    units TEXT NOT NULL,
    price_micro INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS order_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    ref_id TEXT NOT NULL,
    status TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS order_events_ref ON order_events (ref_id);
"""


def _now_iso() -> str:
    return utc_now().isoformat(timespec="microseconds")


def _clean_ts(ts: str | None) -> str:
    if ts is None:
        return _now_iso()
    parse_ts(ts)  # raises ValueError when it is not ISO-8601
    return ts.strip()


def _clean_id(external_id: Any) -> str:
    if not isinstance(external_id, str) or not external_id.strip():
        raise ValueError("external_id must be a non-empty string")
    return external_id.strip()


def _clean_symbol(symbol: Any) -> str:
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be a non-empty string")
    return symbol.strip()


def _positive_micro(value: Any, name: str) -> int:
    micro = to_micro(value, name)
    if micro <= 0:
        raise ValueError(f"{name} must be above zero, got {value!r}")
    return micro


def _usd(micro: int) -> str:
    return f"{from_micro(micro):.2f}"


def _jsonable(data: dict | None) -> str:
    if data is None:
        return "{}"
    if not isinstance(data, dict):
        raise ValueError("data must be a dict or None")
    return json.dumps(data, sort_keys=True, default=str, allow_nan=False)


class _State:
    """Balances obtained by replaying every real (non-dry-run) entry in order."""

    __slots__ = ("cash", "positions", "realized", "dividends", "deposits", "withdrawals")

    def __init__(self) -> None:
        self.cash = 0
        self.positions: dict[str, list] = {}  # symbol -> [quantity Decimal, cost basis micro]
        self.realized = 0
        self.dividends = 0
        self.deposits = 0
        self.withdrawals = 0

    def apply(self, row: sqlite3.Row) -> None:
        kind = row["kind"]
        amount = row["amount_micro"]
        if kind == "deposit":
            self.cash += amount
            self.deposits += amount
        elif kind == "withdrawal":
            self.cash -= amount
            self.withdrawals += amount
        elif kind == "dividend":
            self.cash += amount
            self.dividends += amount
        elif kind == "fill":
            symbol = row["symbol"]
            quantity = Decimal(row["quantity"])
            fee = row["fee_micro"]
            held = self.positions.setdefault(symbol, [Decimal(0), 0])
            if row["side"] == "buy":
                self.cash -= amount + fee
                held[0] += quantity
                held[1] += amount + fee
            else:
                removed = sell_cost_removed(held[0], held[1], quantity)
                self.cash += amount - fee
                held[0] -= quantity
                held[1] -= removed
                self.realized += row["realized_micro"]
            if held[0] <= 0:
                del self.positions[symbol]
        elif kind == "reversal":  # the exact opposite of the fill it names (see Ledger.reverse_fill)
            symbol = row["symbol"]
            quantity = Decimal(row["quantity"])
            fee = row["fee_micro"]
            held = self.positions.setdefault(symbol, [Decimal(0), 0])
            if row["side"] == "buy":
                self.cash += amount + fee
                held[0] -= quantity
                held[1] -= amount + fee
            else:
                self.cash -= amount - fee
                held[0] += quantity
                held[1] += amount - fee - row["realized_micro"]  # the cost basis that sale had removed
                self.realized -= row["realized_micro"]
            if held[0] <= 0:
                del self.positions[symbol]


def sell_cost_removed(held_quantity: Decimal, cost_micro: int, sold_quantity: Decimal) -> int:
    """Cost basis leaving a position when part of it is sold (all of it when everything is sold)."""
    if sold_quantity >= held_quantity:
        return cost_micro
    share = Decimal(cost_micro) * sold_quantity / held_quantity
    return int(share.to_integral_value(rounding=ROUND_HALF_EVEN))


class Ledger:
    """SQLite ledger (created if missing). Safe to share between threads of one process."""

    def __init__(self, db_path: str | os.PathLike) -> None:
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), timeout=30.0, isolation_level=None, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.executescript(_SCHEMA)
        for table in _APPEND_ONLY_TABLES:
            for action in ("UPDATE", "DELETE"):
                self._conn.execute(
                    f"CREATE TRIGGER IF NOT EXISTS {table}_no_{action.lower()} BEFORE {action} ON {table} "
                    f"BEGIN SELECT RAISE(ABORT, 'the ledger is append-only: {action} on {table} is not allowed'); END"
                )
        self._cache: tuple[int, _State] | None = None

    # ------------------------------------------------------------------ plumbing

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:  # pragma: no cover - closing twice is harmless
                pass

    def __enter__(self) -> "Ledger":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _write(self, work):
        """Run `work(conn)` inside one immediate transaction; roll back on any error."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                result = work(self._conn)
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")
            return result

    def _state(self, conn: sqlite3.Connection | None = None) -> _State:
        with self._lock:
            conn = conn or self._conn
            last = conn.execute("SELECT COALESCE(MAX(id), 0) FROM entries").fetchone()[0]
            if self._cache is not None and self._cache[0] == last:
                return self._cache[1]
            state = _State()
            for row in conn.execute("SELECT * FROM entries WHERE dry_run = 0 ORDER BY id"):
                state.apply(row)
            self._cache = (last, state)
            return state

    @staticmethod
    def _add_activity(conn: sqlite3.Connection, ts: str, kind: str, message: str, data: dict | None) -> None:
        conn.execute(
            "INSERT INTO activity (ts, kind, message, data) VALUES (?, ?, ?, ?)",
            (ts, kind, message, _jsonable(data)),
        )

    @staticmethod
    def _existing(conn: sqlite3.Connection, kind: str, external_id: str, dry_run: bool) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM entries WHERE kind = ? AND external_id = ? AND dry_run = ?",
            (kind, external_id, 1 if dry_run else 0),
        ).fetchone()

    # ------------------------------------------------------------------ recording

    def _record_cash(self, kind: str, amount_usd: float, external_id: str, ts: str | None, symbol: str | None) -> bool:
        amount = _positive_micro(amount_usd, "amount_usd")
        ext = _clean_id(external_id)
        when = _clean_ts(ts)

        def work(conn: sqlite3.Connection) -> bool:
            found = self._existing(conn, kind, ext, False)
            if found is not None:
                if found["amount_micro"] != amount or (found["symbol"] or None) != symbol:
                    raise ValueError(
                        f"{kind} {ext!r} is already recorded with a different amount "
                        f"({_usd(found['amount_micro'])} USD, not {_usd(amount)} USD)"
                    )
                return False
            if kind == "withdrawal" and amount > self._state(conn).cash:
                raise ValueError(
                    f"withdrawal of {_usd(amount)} USD is more than the cash available "
                    f"({_usd(self._state(conn).cash)} USD)"
                )
            conn.execute(
                "INSERT INTO entries (ts, kind, external_id, symbol, amount_micro) VALUES (?, ?, ?, ?, ?)",
                (when, kind, ext, symbol, amount),
            )
            label = {"deposit": "Deposit", "withdrawal": "Withdrawal", "dividend": "Dividend"}[kind]
            suffix = f" from {symbol}" if symbol else ""
            data: dict[str, Any] = {"amount_usd": from_micro(amount), "external_id": ext}
            if symbol:
                data["symbol"] = symbol
            self._add_activity(conn, when, kind, f"{label} of {_usd(amount)} USD{suffix}", data)
            return True

        return self._write(work)

    def record_deposit(self, amount_usd: float, external_id: str, ts: str | None = None) -> bool:
        """Record money arriving. True when stored, False when this external_id is already stored."""
        return self._record_cash("deposit", amount_usd, external_id, ts, None)

    def record_withdrawal(self, amount_usd: float, external_id: str, ts: str | None = None) -> bool:
        """Record money leaving. Raises ValueError when it is more than the cash available."""
        return self._record_cash("withdrawal", amount_usd, external_id, ts, None)

    def record_dividend(self, symbol: str, amount_usd: float, external_id: str, ts: str | None = None) -> bool:
        """Record a cash dividend; it counts as lifetime income."""
        return self._record_cash("dividend", amount_usd, external_id, ts, _clean_symbol(symbol))

    def record_fill(
        self,
        symbol: str,
        side: str,
        quantity: float,
        price: float,
        fee_usd: float,
        external_id: str,
        ts: str | None = None,
        dry_run: bool = False,
    ) -> bool:
        """Record an executed order. A dry-run fill is logged but changes no balance or position."""
        sym = _clean_symbol(symbol)
        if side not in SIDES:
            raise ValueError(f"side must be 'buy' or 'sell', got {side!r}")
        qty = to_decimal(quantity, "quantity").quantize(_QTY_QUANT, rounding=ROUND_HALF_EVEN)
        if qty <= 0:
            raise ValueError(f"quantity must be above zero, got {quantity!r}")
        price_dec = to_decimal(price, "price")
        price_micro = decimal_to_micro(price_dec)
        if price_micro <= 0:
            raise ValueError(f"price must be above zero, got {price!r}")
        fee = to_micro(fee_usd, "fee_usd")
        if fee < 0:
            raise ValueError(f"fee_usd must be zero or more, got {fee_usd!r}")
        ext = _clean_id(external_id)
        when = _clean_ts(ts)
        dry = bool(dry_run)

        def work(conn: sqlite3.Connection) -> bool:
            nonlocal qty
            found = self._existing(conn, "fill", ext, dry)
            if found is not None:
                same = (
                    found["symbol"] == sym
                    and found["side"] == side
                    and Decimal(found["quantity"]) == qty
                    and found["price_micro"] == price_micro
                    and found["fee_micro"] == fee
                )
                if not same:
                    raise ValueError(f"fill {ext!r} is already recorded with different details")
                return False
            notional = decimal_to_micro(qty * price_dec)
            realized = 0
            if not dry:
                state = self._state(conn)
                if side == "buy":
                    if notional + fee > state.cash:
                        raise ValueError(
                            f"buy of {sym} costs {_usd(notional + fee)} USD, more than the cash available "
                            f"({_usd(state.cash)} USD)"
                        )
                else:
                    held_qty, held_cost = state.positions.get(sym, (Decimal(0), 0))
                    if qty > held_qty:
                        if qty - held_qty > _QTY_TOLERANCE:
                            raise ValueError(f"cannot sell {qty} {sym}: only {held_qty} held")
                        qty = held_qty
                        notional = decimal_to_micro(qty * price_dec)
                    if qty <= 0:
                        raise ValueError(f"cannot sell {sym}: nothing held")
                    realized = notional - fee - sell_cost_removed(held_qty, held_cost, qty)
            conn.execute(
                "INSERT INTO entries (ts, kind, external_id, dry_run, symbol, side, quantity, price_micro, "
                "amount_micro, fee_micro, realized_micro) VALUES (?, 'fill', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (when, ext, 1 if dry else 0, sym, side, format(qty, "f"), price_micro, notional, fee, realized),
            )
            verb = "Bought" if side == "buy" else "Sold"
            if dry:
                verb = "DRY RUN (nothing traded): would have " + ("bought" if side == "buy" else "sold")
            message = f"{verb} {format(qty.normalize(), 'f')} {sym} at {from_micro(price_micro):.4f} USD ({_usd(notional)} USD)"
            data = {
                "symbol": sym,
                "side": side,
                "quantity": float(qty),
                "price": from_micro(price_micro),
                "notional_usd": from_micro(notional),
                "fee_usd": from_micro(fee),
                "realized_pnl_usd": from_micro(realized),
                "external_id": ext,
                "dry_run": dry,
            }
            self._add_activity(conn, when, "fill", message, data)
            return True

        return self._write(work)

    def log(self, kind: str, message: str, data: dict | None = None, ts: str | None = None) -> None:
        """Append a line to the activity log (the same log real and dry-run actions go to)."""
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError("kind must be a non-empty string")
        if not isinstance(message, str):
            raise ValueError("message must be a string")
        when = _clean_ts(ts)
        payload = _jsonable(data)

        def work(conn: sqlite3.Connection) -> None:
            conn.execute(
                "INSERT INTO activity (ts, kind, message, data) VALUES (?, ?, ?, ?)",
                (when, kind.strip(), message, payload),
            )

        self._write(work)

    def reverse_fill(self, external_id: str, ts: str | None = None) -> bool:
        """Append the exact opposite of one real fill (the ledger stays append-only).

        Cash, the position, its cost basis and realized profit return exactly to what they were
        before that fill. Refused (ValueError) when a later sale of the same fund was computed on
        top of it, or when the cash a reversed sale brought in has been spent. Returns False when
        the fill was already reversed.
        """
        ext = _clean_id(external_id)
        when = _clean_ts(ts)

        def work(conn: sqlite3.Connection) -> bool:
            fill = self._existing(conn, "fill", ext, False)
            if fill is None:
                raise ValueError(f"no fill is recorded under {ext!r}")
            if self._existing(conn, "reversal", ext, False) is not None:
                return False
            later_sale = conn.execute(
                "SELECT 1 FROM entries WHERE kind = 'fill' AND dry_run = 0 AND side = 'sell' AND symbol = ? AND id > ?",
                (fill["symbol"], fill["id"]),
            ).fetchone()
            if later_sale is not None:
                raise ValueError(f"shares of {fill['symbol']} were sold after it, so it can no longer be undone")
            if fill["side"] == "sell" and fill["amount_micro"] - fill["fee_micro"] > self._state(conn).cash:
                raise ValueError("the cash from that sale has already been spent, so it can no longer be undone")
            conn.execute(
                "INSERT INTO entries (ts, kind, external_id, dry_run, symbol, side, quantity, price_micro, "
                "amount_micro, fee_micro, realized_micro) VALUES (?, 'reversal', ?, 0, ?, ?, ?, ?, ?, ?, ?)",
                (when, ext, fill["symbol"], fill["side"], fill["quantity"], fill["price_micro"],
                 fill["amount_micro"], fill["fee_micro"], fill["realized_micro"]),
            )
            message = (
                f"Reversed: {fill['side']} of {fill['quantity']} {fill['symbol']} at "
                f"{from_micro(fill['price_micro']):.4f} USD ({_usd(fill['amount_micro'])} USD)"
            )
            self._add_activity(conn, when, "reversal", message, {"external_id": ext, "symbol": fill["symbol"]})
            return True

        return self._write(work)

    # ------------------------------------------------------------------ balances

    def cash_usd(self) -> float:
        """Funds available: money not invested."""
        return from_micro(self._state().cash)

    def positions(self) -> dict[str, dict]:
        """Held symbols with quantity, cost_basis_usd and avg_cost (cost basis per share)."""
        result: dict[str, dict] = {}
        for symbol, (quantity, cost) in sorted(self._state().positions.items()):
            result[symbol] = {
                "quantity": float(quantity),
                "cost_basis_usd": from_micro(cost),
                "avg_cost": float(Decimal(cost) / Decimal(MICRO) / quantity),
            }
        return result

    def realized_pnl_usd(self) -> float:
        return from_micro(self._state().realized)

    def dividends_usd(self) -> float:
        return from_micro(self._state().dividends)

    def lifetime_income_usd(self) -> float:
        """Realized profit and loss plus dividends. Deposits and withdrawals never count."""
        state = self._state()
        return from_micro(state.realized + state.dividends)

    def net_deposits_usd(self) -> float:
        state = self._state()
        return from_micro(state.deposits - state.withdrawals)

    def equity_usd(self, prices: dict[str, float]) -> float:
        """Cash plus quantity*price of every position; KeyError names a held symbol with no price."""
        state = self._state()
        total = Decimal(state.cash) / Decimal(MICRO)
        for symbol, (quantity, _cost) in sorted(state.positions.items()):
            if symbol not in prices:
                raise KeyError(symbol)
            price = finite_number(prices[symbol], f"price of {symbol}")
            if price < 0:
                raise ValueError(f"price of {symbol} must not be negative")
            total += quantity * Decimal(repr(price))
        return float(total)

    def orders_today(self, day: str) -> int:
        """Number of real fills whose timestamp starts with `day` (YYYY-MM-DD)."""
        if not isinstance(day, str) or not day:
            raise ValueError("day must be a YYYY-MM-DD string")
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM entries WHERE kind = 'fill' AND dry_run = 0 AND substr(ts, 1, ?) = ?",
                (len(day), day),
            ).fetchone()
        return int(row[0])

    def find_fill(self, external_id: str) -> dict | None:
        """The real fill stored under this external_id, or None."""
        with self._lock:
            row = self._existing(self._conn, "fill", _clean_id(external_id), False)
        if row is None:
            return None
        return {
            "external_id": row["external_id"],
            "ts": row["ts"],
            "symbol": row["symbol"],
            "side": row["side"],
            "quantity": float(Decimal(row["quantity"])),
            "price": from_micro(row["price_micro"]),
            "notional_usd": from_micro(row["amount_micro"]),
            "fee_usd": from_micro(row["fee_micro"]),
        }

    # ------------------------------------------------------------------ activity and summaries

    def activity(self, limit: int = 100, since: str | None = None, kind: str | None = None) -> list[dict]:
        """Activity log, newest first; `since` keeps entries at or after that timestamp."""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise ValueError("limit must be a whole number of zero or more")
        clauses, params = [], []
        if since is not None:
            if not isinstance(since, str):
                raise ValueError("since must be an ISO-8601 string")
            clauses.append("ts >= ?")
            params.append(since)
        if kind is not None:
            clauses.append("kind = ?")
            params.append(kind)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT ts, kind, message, data FROM activity {where} ORDER BY ts DESC, id DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
        return [
            {"ts": row["ts"], "kind": row["kind"], "message": row["message"], "data": json.loads(row["data"])}
            for row in rows
        ]

    def activity_as_written(self, kinds: tuple[str, ...], limit: int = 500) -> list[dict]:
        """1.7.2: activity rows of these kinds in the order they were WRITTEN, newest first.

        `activity` sorts by each row's own timestamp, which the caller may have supplied; this sorts by
        the row number, so "what was recorded after that line" has one answer whatever the clocks said.
        """
        if not kinds or isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise ValueError("kinds must not be empty and limit must be a whole number of zero or more")
        marks = ", ".join("?" for _ in kinds)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT ts, kind, message, data FROM activity WHERE kind IN ({marks}) ORDER BY id DESC LIMIT ?",
                (*kinds, limit),
            ).fetchall()
        return [
            {"ts": row["ts"], "kind": row["kind"], "message": row["message"], "data": json.loads(row["data"])}
            for row in rows
        ]

    def activity_first_ts(self) -> str | None:
        """Timestamp of the oldest activity row, or None when the log is empty."""
        with self._lock:
            row = self._conn.execute("SELECT MIN(ts) FROM activity").fetchone()
        return row[0] if row and row[0] else None

    def activity_kinds(self) -> list[str]:
        with self._lock:
            return [row[0] for row in self._conn.execute("SELECT DISTINCT kind FROM activity ORDER BY kind")]

    def summary(self, start: str, end: str) -> dict:
        """Totals of real entries from `start` to `end` inclusive (dates or full timestamps)."""
        if not isinstance(start, str) or not isinstance(end, str) or not start or not end:
            raise ValueError("start and end must be non-empty ISO-8601 strings")
        if start[: len(end)] > end:
            raise ValueError("start must not be after end")
        totals = dict.fromkeys(("buys", "sells", "fees", "dividends", "realized", "deposits", "withdrawals"), 0)
        fills = 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM entries WHERE dry_run = 0 AND ts >= ? AND substr(ts, 1, ?) <= ? ORDER BY id",
                (start, len(end), end),
            ).fetchall()
        for row in rows:
            kind = row["kind"]
            if kind == "fill":
                fills += 1
                totals["buys" if row["side"] == "buy" else "sells"] += row["amount_micro"]
                totals["fees"] += row["fee_micro"]
                totals["realized"] += row["realized_micro"]
            elif kind == "reversal":  # a correction: it takes the reversed fill out of the totals again
                fills -= 1
                totals["buys" if row["side"] == "buy" else "sells"] -= row["amount_micro"]
                totals["fees"] -= row["fee_micro"]
                totals["realized"] -= row["realized_micro"]
            elif kind == "dividend":
                totals["dividends"] += row["amount_micro"]
            elif kind == "deposit":
                totals["deposits"] += row["amount_micro"]
            elif kind == "withdrawal":
                totals["withdrawals"] += row["amount_micro"]
        result = {
            "start": start,
            "end": end,
            "fills": fills,
            "buys_usd": from_micro(totals["buys"]),
            "sells_usd": from_micro(totals["sells"]),
            "fees_usd": from_micro(totals["fees"]),
            "dividends_usd": from_micro(totals["dividends"]),
            "realized_pnl_usd": from_micro(totals["realized"]),
            "deposits_usd": from_micro(totals["deposits"]),
            "withdrawals_usd": from_micro(totals["withdrawals"]),
        }
        income = totals["realized"] + totals["dividends"]
        result["text"] = (
            f"From {start} to {end} Meowth recorded {fills} fill{'' if fills == 1 else 's'}: "
            f"it bought {_usd(totals['buys'])} USD and sold {_usd(totals['sells'])} USD of funds "
            f"and paid {_usd(totals['fees'])} USD in fees. "
            f"Realized profit and loss was {_usd(totals['realized'])} USD and dividends were "
            f"{_usd(totals['dividends'])} USD, so income for the period was {_usd(income)} USD. "
            f"Deposits were {_usd(totals['deposits'])} USD and withdrawals were {_usd(totals['withdrawals'])} USD; "
            "neither counts as income."
        )
        return result

    # ------------------------------------------------------------------ daily snapshots and benchmark

    def sync_benchmark(self, benchmark_price: float) -> int:
        """Give every deposit and withdrawal that has none yet a benchmark lot at this price.

        The benchmark answers "what if the same net deposits had simply been held in the S&P 500
        fund": a deposit buys units at the price seen when it is first synced, a withdrawal sells.
        """
        price = finite_number(benchmark_price, "benchmark_price")
        if price <= 0:
            raise ValueError("benchmark_price must be above zero")
        price_dec = Decimal(repr(price))

        def work(conn: sqlite3.Connection) -> int:
            rows = conn.execute(
                "SELECT e.id, e.ts, e.kind, e.amount_micro FROM entries e LEFT JOIN benchmark_lots b ON b.entry_id = e.id "
                "WHERE e.dry_run = 0 AND e.kind IN ('deposit', 'withdrawal') AND b.entry_id IS NULL ORDER BY e.id"
            ).fetchall()
            for row in rows:
                units = (Decimal(row["amount_micro"]) / Decimal(MICRO) / price_dec).quantize(_QTY_QUANT)
                if row["kind"] == "withdrawal":
                    units = -units
                conn.execute(
                    "INSERT INTO benchmark_lots (entry_id, ts, units, price_micro) VALUES (?, ?, ?, ?)",
                    (row["id"], row["ts"], format(units, "f"), decimal_to_micro(price_dec)),
                )
            return len(rows)

        return self._write(work)

    def benchmark_usd(self, benchmark_price: float) -> float:
        """Value today of the benchmark lots at this price (never below zero)."""
        price = finite_number(benchmark_price, "benchmark_price")
        with self._lock:
            units = sum((Decimal(row[0]) for row in self._conn.execute("SELECT units FROM benchmark_lots")), Decimal(0))
        return max(0.0, float(units * Decimal(repr(price))))

    def record_snapshot(
        self, day: str, equity_usd: float, lifetime_income_usd: float, benchmark_usd: float, ts: str | None = None
    ) -> bool:
        """Store the one snapshot of `day` (YYYY-MM-DD). False when that day already has one."""
        if not isinstance(day, str) or len(day) != 10:
            raise ValueError("day must be a YYYY-MM-DD string")
        parse_ts(day)
        values = (
            to_micro(equity_usd, "equity_usd"),
            to_micro(lifetime_income_usd, "lifetime_income_usd"),
            to_micro(benchmark_usd, "benchmark_usd"),
        )
        when = _clean_ts(ts)

        def work(conn: sqlite3.Connection) -> bool:
            if conn.execute("SELECT 1 FROM snapshots WHERE day = ?", (day,)).fetchone() is not None:
                return False
            conn.execute(
                "INSERT INTO snapshots (day, ts, equity_micro, income_micro, benchmark_micro) VALUES (?, ?, ?, ?, ?)",
                (day, when, *values),
            )
            return True

        return self._write(work)

    def series(self, metric: str) -> list[list]:
        """[[timestamp, value], ...] of the daily snapshots, oldest first."""
        if metric not in SERIES_METRICS:
            raise ValueError(f"metric must be one of {', '.join(SERIES_METRICS)}")
        column = {"equity": "equity_micro", "income": "income_micro", "benchmark": "benchmark_micro"}[metric]
        with self._lock:
            rows = self._conn.execute(f"SELECT ts, {column} FROM snapshots ORDER BY day").fetchall()
        return [[row[0], from_micro(row[1])] for row in rows]

    def entries(self, limit: int = 5000) -> list[dict]:
        """2.1.0: the newest `limit` real entries, oldest first. Read only: fills, deposits, withdrawals, dividends, reversals."""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise ValueError("limit must be a whole number, zero or more")
        with self._lock:
            rows = self._conn.execute("SELECT * FROM entries WHERE dry_run = 0 ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [
            {
                "ts": row["ts"], "kind": row["kind"], "id": row["external_id"], "symbol": row["symbol"], "side": row["side"],
                "quantity": None if row["quantity"] is None else float(row["quantity"]),
                "price": None if row["price_micro"] is None else from_micro(row["price_micro"]),
                "amount_usd": from_micro(row["amount_micro"]), "fee_usd": from_micro(row["fee_micro"]),
                "realized_usd": from_micro(row["realized_micro"]),
            }
            for row in reversed(rows)
        ]

    # ------------------------------------------------------------------ broker order events

    def record_order_event(self, ref_id: str, status: str, data: dict | None = None, ts: str | None = None) -> None:
        """Append the latest known state of a broker order (submitted, uncertain, filled, ...)."""
        ref = _clean_id(ref_id)
        if not isinstance(status, str) or not status:
            raise ValueError("status must be a non-empty string")
        when = _clean_ts(ts)
        payload = _jsonable(data)

        def work(conn: sqlite3.Connection) -> None:
            conn.execute(
                "INSERT INTO order_events (ts, ref_id, status, data) VALUES (?, ?, ?, ?)", (when, ref, status, payload)
            )

        self._write(work)

    def order_state(self, ref_id: str) -> dict | None:
        """The most recent event of a broker order, or None when the order is unknown."""
        with self._lock:
            row = self._conn.execute(
                "SELECT ts, ref_id, status, data FROM order_events WHERE ref_id = ? ORDER BY id DESC LIMIT 1",
                (_clean_id(ref_id),),
            ).fetchone()
        if row is None:
            return None
        return {"ts": row["ts"], "ref_id": row["ref_id"], "status": row["status"], "data": json.loads(row["data"])}

    def orders_book(self) -> list[dict]:
        """Every order ever sent, oldest first: its latest state plus when it was first sent."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT e.ts, e.ref_id, e.status, e.data, f.first_ts FROM order_events e JOIN "
                "(SELECT ref_id, MAX(id) AS last_id, MIN(ts) AS first_ts FROM order_events GROUP BY ref_id) f "
                "ON e.id = f.last_id ORDER BY e.id"
            ).fetchall()
        return [
            {"ts": row["ts"], "first_ts": row["first_ts"], "ref_id": row["ref_id"], "status": row["status"],
             "data": json.loads(row["data"])}
            for row in rows
        ]

    def open_orders(self) -> list[dict]:
        """The open-order book: orders that are not yet filled, closed or proven never placed."""
        return [order for order in self.orders_book() if order["status"] in OPEN_ORDER_STATES]

    def update_order(self, ref_id: str, status: str, ts: str | None = None, **fields: Any) -> dict:
        """Set an order's state, keeping everything already known about it.

        The new event carries the earlier fields plus `fields`. Nothing is written when neither
        the state nor any field changes, so repeated look-ups do not grow the table.
        """
        current = self.order_state(ref_id)
        data = dict(current["data"]) if current else {}
        data.update({key: value for key, value in fields.items() if value is not None})
        if current is None or current["status"] != status or current["data"] != data:
            self.record_order_event(ref_id, status, data, ts=ts)
        return {"ref_id": ref_id, "status": status, "data": data}

    def order_refs_on(self, day: str) -> int:
        """Number of distinct orders sent (or sent again) to a broker on `day` (YYYY-MM-DD)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(DISTINCT ref_id) FROM order_events "
                "WHERE status IN ('sending', 'sent') AND substr(ts, 1, ?) = ?",
                (len(day), day),
            ).fetchone()
        return int(row[0])

    # ------------------------------------------------------------------ backup

    def backup(self, destination: str | os.PathLike) -> Path:
        """Copy the whole database to `destination` with SQLite's online backup."""
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        if tmp.exists():
            tmp.unlink()
        with self._lock:
            copy = sqlite3.connect(str(tmp))
            try:
                self._conn.backup(copy)
            finally:
                copy.close()
        os.replace(tmp, target)
        return target

