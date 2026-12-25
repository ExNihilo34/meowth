"""What happened since the owner last looked at the window. No Qt.

A look = one refresh while the window is in front, with the account and the books read together. What the account earned
is its value minus all money ever put in, so a deposit in between is never taken for a gain.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from ..util import money, parse_ts
from . import model, record

AWAY = timedelta(hours=4)  # a shorter break is the same visit
NAMES = 6


def look(state: dict, entries: Any, now: datetime) -> dict | None:
    """This moment as a note to compare with later; None when the figures cannot carry a comparison."""
    value = state.get("equity_usd")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or not isinstance(entries, list):
        return None
    if len(entries) >= record.ENTRIES_KEPT:  # the oldest deposits are not in the answer any more
        return None
    put_in = sum(amount for _when, amount in record._flows(entries))
    return {"at": now.isoformat(timespec="seconds"), "mode": str(state.get("mode") or ""), "value": round(float(value), 2),
            "earned": round(float(value) - put_in, 2)}


def readable(note: Any) -> dict | None:
    """A note read back from disk, or None when it is not one."""
    if not isinstance(note, dict) or set(note) != {"at", "mode", "value", "earned"} or not isinstance(note["mode"], str):
        return None
    if any(isinstance(note[k], bool) or not isinstance(note[k], (int, float)) or not abs(note[k]) < 1e12 for k in ("value", "earned")):
        return None
    try:
        return note if parse_ts(note["at"]).tzinfo else None
    except (TypeError, ValueError, AttributeError):
        return None


def away(before: dict | None, now: datetime) -> bool:
    return before is not None and now - parse_ts(before["at"]) >= AWAY


def _names(symbols: list[str]) -> str:
    known = list(dict.fromkeys(symbols))
    return ", ".join(known[:NAMES]) + (f" and {len(known) - NAMES} more" if len(known) > NAMES else "")


def story(before: dict | None, after: dict | None, entries: Any) -> list[tuple[str, str, str]]:
    """[(label, value, tone)] for the card; [] when there is nothing to compare."""
    if before is None or after is None or before["mode"] != after["mode"]:
        return []
    gain = after["earned"] - before["earned"]
    moved = after["value"] - before["value"] - gain
    share = f"  ({gain / before['value']:+.1%})" if before["value"] > 1 and abs(moved) < 0.005 and abs(gain) > 0.004 else ""
    out = [("Investments", model.signed(gain) + share, "good" if gain > 0.004 else "bad" if gain < -0.004 else "")]
    if abs(moved) > 0.004:
        out.append(("Added" if moved > 0 else "Taken out", money(abs(moved)), ""))
    since, bought, sold, brought = parse_ts(before["at"]), [], [], 0.0
    for fill in record.trades(entries):
        try:
            if parse_ts(fill.get("ts")) <= since:
                continue
        except (TypeError, ValueError):
            continue
        name = str(fill.get("symbol") or "?")
        if fill.get("side") == "sell":
            sold.append(name)
            brought += model._num(fill.get("realized_usd"))
        elif not str(fill.get("id") or "").startswith("transfer-"):
            bought.append(name)
    if bought:
        out.append(("Bought", _names(bought), ""))
    if sold:
        out.append(("Sold", f"{_names(sold)} ({model.signed(brought)})", ""))
    if not bought and not sold:
        out.append(("Trades", "none", ""))
    return out
