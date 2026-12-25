"""1.9.8: holdings moved into Meowth's account that are NOT on the owner's allow-list.

Before 1.9.8 such shares raised NEEDS_ATTENTION and stopped every new buy until the owner edited config.toml
(owner, 2026-12-06: "please ensure that this does not occur again in the future"). Now, with
adopt_transfers = true, the engine takes them into the books like listed ones and writes them here:

    <home>/data/adopted_symbols.json
    {"adopted": {"NIO": {"ts": "...", "quantity": 50.0, "price": 2.39}},
     "pending": {"XYZ": "2026-12-06T00:00:00+00:00"}}

"adopted" symbols are added to the allow-list and to optional_funds every time config.toml is loaded
(merge_into), so the rule judges them on the monthly history they have (the 1.9.2 young-fund rule): with
2 or more month-end closes they are ranked, kept or sold like anything else; with fewer they are held as
they are and kept out of the pot. config.toml itself is never changed.

"pending" symbols are ones Robinhood shows more shares of than the books, but for which no usable price
could be read yet. They are tried again at every check, and they do not raise NEEDS_ATTENTION until
GRACE_DAYS have passed since they were first seen.
"""
from __future__ import annotations

import dataclasses
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .util import atomic_write_json, parse_ts, read_text_with_retry

log = logging.getLogger(__name__)

FILE_NAME = "adopted_symbols.json"
GRACE_DAYS = 3


def path(home: str | Path) -> Path:
    return Path(home) / "data" / FILE_NAME


def load(home: str | Path, to_change: bool = False) -> dict[str, dict]:
    """The file's contents; an empty record when it is missing or damaged.

    A file Windows refuses to open also reads as empty, except `to_change`: then the OSError is raised (2.8.0),
    because saving an empty record would erase every adopted symbol.
    """
    record: dict[str, dict] = {"adopted": {}, "pending": {}}
    try:
        raw = json.loads(read_text_with_retry(path(home)))
    except FileNotFoundError:
        return record
    except (OSError, ValueError) as exc:
        if to_change and isinstance(exc, OSError):
            raise
        log.warning("%s could not be read (%s); treated as empty", FILE_NAME, exc)
        return record
    if isinstance(raw, dict):
        for key in record:
            if isinstance(raw.get(key), dict):
                record[key] = {str(k): v for k, v in raw[key].items() if isinstance(k, str) and k}
    return record


def save(home: str | Path, record: dict[str, dict]) -> None:
    target = path(home)
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(target, record)


def symbols(home: str | Path, sure: bool = False) -> tuple[str, ...]:
    """The adopted off-list symbols, sorted. `sure`: a file Windows refuses to open raises OSError, it is not "none"."""
    return tuple(sorted(load(home, to_change=sure)["adopted"]))


def in_books(ledger: Any) -> dict[str, dict]:
    """2.14.0: {symbol: what was logged} for held symbols that the books say were taken in from off the list.

    The books are the second witness: a damaged, emptied or deleted file must not get these shares sold.
    """
    held = ledger.positions()
    found: dict[str, dict] = {}
    for item in ledger.activity(limit=1000, kind="transfer"):  # newest first
        data = item.get("data") or {}
        if data.get("off_list") and data.get("symbol") in held:
            found.setdefault(str(data["symbol"]), {**data, "ts": item.get("ts")})
    return found


def forget(home: str | Path, symbol: str) -> None:
    """Take back a record_adopted whose shares could not be booked after all."""
    record = load(home, to_change=True)
    if record["adopted"].pop(symbol, None) is not None:
        save(home, record)


def record_adopted(home: str | Path, symbol: str, quantity: float, price: float, ts: str) -> None:
    record = load(home, to_change=True)  # a "pending" line stays until the shares are booked: clear_pending
    entry = record["adopted"].setdefault(symbol, {"ts": ts})
    entry.update({"quantity": float(quantity), "price": float(price)})
    save(home, record)


def note_pending(home: str | Path, symbol: str, ts: str) -> str:
    """Remember when extra shares of `symbol` without a usable price were first seen; returns that time."""
    try:
        record = load(home, to_change=True)
        first = record["pending"].get(symbol)
        if not isinstance(first, str):
            record["pending"][symbol] = first = ts
            save(home, record)
    except OSError as exc:  # noted at the next check instead
        log.warning("%s cannot be used right now (%s)", FILE_NAME, exc)
        return ts
    return first


def clear_pending(home: str | Path, symbol: str) -> None:
    try:
        record = load(home, to_change=True)
        if record["pending"].pop(symbol, None) is not None:
            save(home, record)
    except OSError as exc:  # an old "pending" line is harmless once the shares are in the books
        log.warning("%s cannot be used right now (%s)", FILE_NAME, exc)


def in_grace(home: str | Path, symbol: str, moment: datetime) -> bool:
    """True while extra shares of `symbol` are waiting for a price and were first seen under GRACE_DAYS ago."""
    first = load(home)["pending"].get(symbol)
    if not isinstance(first, str):
        return False
    try:
        return moment - parse_ts(first) < timedelta(days=GRACE_DAYS)
    except (TypeError, ValueError):
        return False


def merge_into(cfg: Any, extra: tuple[str, ...]) -> Any:
    """A copy of the owner's settings with the adopted symbols on the allow-list and judged as optional funds.

    Symbols already on the allow-list are left exactly as the owner set them (a listed company stays a company).
    """
    new = tuple(symbol for symbol in extra if symbol not in set(cfg.allowlist))
    if not new:
        return cfg
    return dataclasses.replace(
        cfg,
        allowlist=tuple(cfg.allowlist) + new,
        optional_funds=tuple(cfg.optional_funds) + new,
    )
