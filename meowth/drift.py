"""1.11.0: the quiet rebalance. A small drift from the targets is not worth an order.

Before 1.11.0 every difference of min_trade_usd (5 dollars) or more between a holding and its target became an
order, and a month only counted as finished when no such difference was left. Prices move all day, so one deposit
could set off a chain of tiny sells and buys, each paying the spread (2026-12-15: 100 dollars arrived, 16 orders
went out, OKTA was bought and partly sold again 31 minutes later).

With `rebalance_band` set (a share of the pot, e.g. 0.01 = 1%), plan_rebalance hands its orders to quiet_orders:

  always carried out      a sell that leaves a position for good (target weight 0), the first buy of a new
                          holding, and every difference of the band or more
  dropped                 a trim (sell) smaller than the band
  only with spare money   a top-up (buy) smaller than the band: paid from money that is really free after the
                          orders above, largest gap first, so new cash is still invested the same day
  put back when needed    dropped trims, largest first, when the orders that must happen need their money

Pure function, no I/O. With a band of 0 the plan is returned unchanged (1.10.2 behaviour).
"""

from __future__ import annotations

import math
from typing import Sequence

MAX_BAND = 0.25


def band_ok(value: object) -> bool:
    """True when `value` is a usable rebalance_band: a finite number from 0.0 to MAX_BAND."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    number = float(value)
    return math.isfinite(number) and 0.0 <= number <= MAX_BAND


def _must(order: dict, band_usd: float) -> bool:
    if float(order["notional_usd"]) >= band_usd:
        return True
    if order["side"] == "sell":
        return float(order.get("target_weight") or 0.0) == 0.0  # leaving the position
    return float(order.get("current_usd") or 0.0) <= 0.0        # a new holding


def quiet_orders(
    orders: Sequence[dict],
    cash: float,
    spendable: float,
    band_usd: float,
    min_trade_usd: float,
) -> list[dict]:
    """The orders worth sending, sells first then buys, in the order plan_rebalance made them.

    orders         plan_rebalance's orders (side, notional_usd, target_weight, current_usd, ...)
    cash           dollars of cash in the books now
    spendable      dollars the targets want moved into holdings in total (target holdings - holdings now)
    band_usd       differences below this many dollars are "small"
    min_trade_usd  no order below this is ever made

    The dicts of orders that are kept whole are returned as they came; a top-up cut down to the money there is
    comes back as a copy with a smaller notional_usd.
    """
    if not band_usd or band_usd <= 0:
        return list(orders)
    sells = [o for o in orders if o["side"] == "sell"]
    buys = [o for o in orders if o["side"] == "buy"]
    keep_sells = [o for o in sells if _must(o, band_usd)]
    keep_buys = [o for o in buys if _must(o, band_usd)]
    small_sells = sorted((o for o in sells if not _must(o, band_usd)), key=lambda o: (-float(o["notional_usd"]), o["symbol"]))
    small_buys = sorted((o for o in buys if not _must(o, band_usd)), key=lambda o: (-float(o["notional_usd"]), o["symbol"]))

    def free() -> float:
        raised = sum(float(o["notional_usd"]) for o in keep_sells)
        spent = sum(float(o["notional_usd"]) for o in keep_buys)
        return min(float(cash), float(spendable)) + raised - spent

    # The orders that must happen come first: when they lack money, the largest dropped trims pay for them.
    while small_sells and free() < -0.005:
        keep_sells.append(small_sells.pop(0))

    # Money that is really free tops up the largest small gaps.
    left = free()
    topped: list[dict] = []
    for order in small_buys:
        if left < min_trade_usd:
            break
        amount = min(float(order["notional_usd"]), left)
        if amount < min_trade_usd:
            continue
        if amount < float(order["notional_usd"]):
            order = dict(order, notional_usd=amount)
        topped.append(order)
        left -= amount
    keep_buys += topped

    def in_plan_order(kept: list[dict], original: list[dict]) -> list[dict]:
        place = {o["symbol"]: i for i, o in enumerate(original)}
        return sorted(kept, key=lambda o: place[o["symbol"]])

    return in_plan_order(keep_sells, sells) + in_plan_order(keep_buys, buys)
