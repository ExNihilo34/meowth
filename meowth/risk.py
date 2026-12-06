"""Hard limits, enforced in code. `check_order` is pure: every limit and every fact it needs is
passed in explicitly, so nothing outside this function can loosen a rule."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .config import Config


@dataclass(frozen=True)
class Decision:
    allowed: bool
    needs_approval: bool
    reason: str


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _refuse(reason: str) -> Decision:
    return Decision(allowed=False, needs_approval=False, reason=reason)


def hands_free_month_cap(cfg: Config) -> float:
    """The most dollars of orders that may go out WITHOUT the owner's approval in one calendar month.

    The owner's number from config.toml when he set one; otherwise twice the pot cap, which is one
    complete change of holdings (sell everything once, buy everything once). With a pot cap of 0
    and no number of his own there is no ceiling (nothing can be bought; sells may wind down).
    """
    chosen = cfg.hands_free_month_cap_usd
    if chosen is not None:
        return float(chosen)
    pot = float(cfg.pot_cap_usd)
    # A pot cap of 0 already blocks every buy; what is left is selling down, which a derived ceiling
    # of "twice nothing" must not stall. Only a ceiling the owner typed himself can be zero.
    return 2.0 * pot if pot > 0 else math.inf


def may_skip_approval(side: str, notional_usd: float, *, cfg: Config, hands_free_usd_this_month: float) -> bool:
    """True when this order may go to the broker without the owner pressing Approve.

    Called only for an order that already passed every hard limit (allow-list, STOP file, daily
    count, per-order cap, pot cap, cash). Pure: everything it may look at is passed in.
      side                        "buy" or "sell"
      notional_usd                this order's size in dollars
      cfg.approval_threshold_usd  the owner's dial: 0.0 means "ask me about everything"
      hands_free_month_cap(cfg)   the month's ceiling for approval-free orders, in dollars
      hands_free_usd_this_month   dollars of approval-free orders already sent this month
    """
    # Written by Claude on 2026-11-19 at the owner's request ("run the learn by doing instructions").
    # Three rules, each one a way of saying "when in doubt, ask":
    ceiling = hands_free_month_cap(cfg)
    # 1. Either dial at zero means "ask me about everything", whatever the other one says.
    if cfg.approval_threshold_usd <= 0 or ceiling <= 0:
        return False
    # 2. An order at or above the owner's dial always asks (the 1.1 behaviour, unchanged).
    if notional_usd >= cfg.approval_threshold_usd:
        return False
    # 3. An order that would carry the month's approval-free total past the ceiling asks: the ceiling
    #    is never crossed, not even by the last order. Buys and sells count alike, because a monthly
    #    rebalance sells first and buys second; letting sells through freely while the buys wait would
    #    leave the pot sitting in cash, which is a position nobody chose. (One cent of float slack.)
    return hands_free_usd_this_month + notional_usd <= ceiling + 0.005


def check_order(
    symbol: str,
    side: str,
    notional_usd: float,
    *,
    cfg: Config,
    cash_usd: float,
    invested_usd: float,
    orders_today: int,
    stop_file_present: bool,
    hands_free_usd_this_month: float = 0.0,
) -> Decision:
    """Decide whether one order may be sent. A refusal names the rule that stopped it.

    Sells of any symbol are allowed while the STOP file is present and without the buy-only
    limits, so a position can always be closed.
    """
    if side not in ("buy", "sell"):
        return _refuse(f"invalid side {side!r}: side must be 'buy' or 'sell'")
    if not _finite(notional_usd) or notional_usd <= 0:
        return _refuse(f"invalid notional {notional_usd!r}: notional_usd must be a finite number above zero")
    if not isinstance(symbol, str) or not symbol:
        return _refuse("invalid symbol: symbol must be a non-empty string")
    limits = (cfg.pot_cap_usd, cfg.max_order_usd, cfg.approval_threshold_usd, cfg.max_orders_per_day)
    if not all(_finite(limit) and limit >= 0 for limit in limits):
        return _refuse("invalid config: a cap or limit is not a finite number of zero or more")
    if not _finite(cash_usd) or not _finite(invested_usd) or not _finite(orders_today):
        return _refuse("invalid account facts: cash_usd, invested_usd and orders_today must be finite numbers")

    is_buy = side == "buy"
    if is_buy and symbol not in cfg.allowlist:
        return _refuse(f"allow-list: {symbol} is not on the allowlist, so it may not be bought")
    if is_buy and stop_file_present:
        return _refuse("STOP file present: the kill switch blocks every buy (stop_file_present)")
    if orders_today >= cfg.max_orders_per_day:
        return _refuse(
            f"daily order limit reached: orders_today {orders_today} >= max_orders_per_day {cfg.max_orders_per_day}"
        )
    if is_buy and notional_usd > cfg.max_order_usd:
        return _refuse(
            f"per-order cap: notional {notional_usd:.2f} USD is above max_order_usd {cfg.max_order_usd:.2f} USD"
        )
    if is_buy and invested_usd + notional_usd > cfg.pot_cap_usd:
        return _refuse(
            f"pot cap: invested {invested_usd:.2f} USD + notional {notional_usd:.2f} USD would exceed "
            f"pot_cap_usd {cfg.pot_cap_usd:.2f} USD"
        )
    if is_buy and notional_usd > cash_usd:
        return _refuse(f"insufficient cash: notional {notional_usd:.2f} USD is above cash_usd {cash_usd:.2f} USD")

    if not _finite(hands_free_usd_this_month) or hands_free_usd_this_month < 0:
        return _refuse("invalid account facts: hands_free_usd_this_month must be a finite number of zero or more")
    needs_approval = not may_skip_approval(
        side, notional_usd, cfg=cfg, hands_free_usd_this_month=float(hands_free_usd_this_month)
    )
    reason = "allowed; needs the owner's approval" if needs_approval else "allowed"
    return Decision(allowed=True, needs_approval=needs_approval, reason=reason)


def check_liquidation(symbol: str, notional_usd: float) -> Decision:
    """The owner-commanded exit path: a sell of a held position.

    Liquidation needs no approval, ignores the STOP file and is exempt from the daily order
    count, so the owner can always get out. Only the order itself is validated.
    """
    if not isinstance(symbol, str) or not symbol:
        return _refuse("invalid symbol: symbol must be a non-empty string")
    if not _finite(notional_usd) or notional_usd <= 0:
        return _refuse(f"invalid notional {notional_usd!r}: notional_usd must be a finite number above zero")
    return Decision(allowed=True, needs_approval=False, reason="allowed: owner-commanded liquidation")
