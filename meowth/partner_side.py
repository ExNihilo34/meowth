"""Meowth's seat in the meeting room (1.7.0 with Zapp; 1.9.3 the room of all agents; 1.9.4 the owner's own number
of picks is always inside the range Meowth may choose from). The shared rules are in
partners.py; this file is what is Meowth's own: its settings, its desk and its model call.

What Meowth may choose for itself is a layer on top of the owner's config.toml, which is never edited:
  * the rule's three numbers: top_n, sma_months, core_weight;
  * size_scale: the share of the pot Meowth puts to work (1 = all of it);
  * with the owner's freedom level "limits": a working pot, per-order limit and orders per day. The engine uses
    the LOWER of the owner's figure and the working one, so these can never loosen anything.
The layer is taken up once a month, when the month's rebalance begins (engine.freeze_partner_values), so a change
made today shows at the next monthly rebalance. `!partner off` in #zapp takes the layer out."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Callable

from . import __version__, partners
from .util import external_actions_blocked

log = logging.getLogger(__name__)

VOICE = ("You are Jacob's stock-fund trading agent: a hardened Wall Street trader who talks like Meowth. Keep the "
         "voice in the wording only: every number you state must be one from the desks in front of you. You "
         "rebalance your funds and stocks once a month, so a setting you change takes effect at your NEXT monthly "
         "rebalance (see next_rebalance on your desk), not today.")
STRATEGY = ("top_n", "sma_months", "core_weight", "size_scale")
TOP_N_ROOM_MAX = 5  # the most picks Meowth may choose for itself, unless the owner's own top_n is higher (1.9.4)
LIMITS = ("work_pot_usd", "work_max_order_usd", "work_max_orders_per_day")
ANSWER_TOKENS = 2200  # 1.9.3: the answer may now also carry advice, a plan and notes (was 1400)


def current_pot(runtime: Any) -> tuple[float, str]:
    """(the pot the next rebalance would start from, where that figure comes from). With pot_source
    "buying_power" in live mode that is the money really in Meowth's own account: the broker's buying power
    (read within the last three minutes) plus what Meowth holds. Otherwise the owner's fixed pot_cap_usd."""
    engine = runtime.engine
    owner = engine.owner_cfg()
    fixed = float(owner.pot_cap_usd)
    if owner.pot_source != "buying_power":
        return fixed, "fixed by Jacob (pot_cap_usd)"
    reader = getattr(engine, "buying_power_now", None)
    power = reader()[0] if callable(reader) else None
    if power is None:
        return fixed, "Jacob's fallback figure: the account's buying power has not been read in the last 3 minutes"
    try:
        invested = float(runtime.chat_status()["invested_usd"])
    except Exception:
        invested = 0.0
    capital = round(power + invested, 2)
    try:
        from . import fleet_allocation

        limit, _note = fleet_allocation.limit_for("Meowth", capital, time.time(), getattr(engine, "allocation_folder", None))
        if limit is not None:
            capital = round(min(capital, float(limit)), 2)
    except Exception:
        pass
    return capital, "all the money in Meowth's own account (buying power + holdings)"


def top_n_max(owner: Any) -> int:
    """1.9.4: the most picks Meowth may choose: TOP_N_ROOM_MAX, or the owner's own top_n when that is higher,
    and never more than the allow-list holds. So the owner's setting is inside the range whenever the list holds
    that many funds."""
    own = owner.top_n if isinstance(owner.top_n, int) and not isinstance(owner.top_n, bool) else 0
    return min(max(TOP_N_ROOM_MAX, own), len(owner.allowlist))


def knobs(engine: Any, pot: float | None = None) -> dict[str, dict]:
    """Every setting Meowth may hold, with the value chosen now (in force from the next monthly rebalance).
    `pot`: the pot in force now (current_pot); None = the owner's pot_cap_usd."""
    owner = engine.owner_cfg()
    pot_max = float(owner.pot_cap_usd) if pot is None else float(pot)
    chosen = engine.partner_values or {}
    out: dict[str, dict] = {
        # 1.9.4: the owner's own top_n is always inside the range. Before, an owner's 8 was shown to the model as
        # "outside 1 to 5", and the model "corrected" it to 5 (2026-11-26). Never above the owner's figure when
        # that is above TOP_N_ROOM_MAX, and never more picks than there are symbols.
        "top_n": {"type": "int", "group": "strategy", "min": 1, "max": top_n_max(owner),
                  "value": chosen.get("top_n", owner.top_n),
                  "what": "how many of the strongest funds are held (each gets an equal share of what is not in the core)"},
        "sma_months": {"type": "int", "group": "strategy", "min": 2, "max": 12,
                       "value": chosen.get("sma_months", owner.sma_months),
                       "what": "a fund is held only while above its average of this many month-end closes; "
                               "otherwise its share stays in cash"},
        "size_scale": {"type": "float", "group": "strategy", "min": 0.25, "max": 1.0,
                       "value": chosen.get("size_scale", 1.0),
                       "what": "share of the pot put to work: lower it when the room judges the risk is high, 1 = all"},
    }
    if owner.core_symbol in owner.allowlist:
        out["core_weight"] = {"type": "float", "group": "strategy", "min": 0.0, "max": 1.0,
                              "value": chosen.get("core_weight", owner.core_weight),
                              "what": f"share of the pot always held in {owner.core_symbol}, whatever the ranking says"}
    out["work_pot_usd"] = {"type": "float", "group": "limits", "min": 0.0, "max": pot_max,
                           "value": min(pot_max, float(chosen.get("work_pot_usd", pot_max))),
                           "what": "most dollars invested (never above Jacob's pot or what the account holds)"}
    out["work_max_order_usd"] = {"type": "float", "group": "limits", "min": 5.0, "max": float(owner.max_order_usd),
                                 "value": chosen.get("work_max_order_usd", float(owner.max_order_usd)),
                                 "what": "largest single order in dollars (never above Jacob's own limit, the max here)"}
    out["work_max_orders_per_day"] = {"type": "int", "group": "limits", "min": 0, "max": int(owner.max_orders_per_day),
                                      "value": int(chosen.get("work_max_orders_per_day", owner.max_orders_per_day)),
                                      "what": "most orders per day (never above Jacob's own limit, the max here)"}
    return out


def desk(runtime: Any) -> dict:
    """What Meowth shows the room: trading facts only, no keys and no account number."""
    status = runtime.chat_status()
    owner = runtime.engine.owner_cfg()
    reader = getattr(runtime.engine, "buying_power_now", None)
    power, age = reader() if callable(reader) else (None, None)
    pot, pot_from = current_pot(runtime)
    return {
        "what": (f"{len(owner.allowlist)} US-listed funds" + (" and stocks" if owner.stocks else "") + " on Robinhood, "
                 "monthly momentum with a trend filter, rebalanced once a month"),
        "version": __version__,
        "mode": status["mode"] + (" (paused)" if status.get("live_paused") else ""),
        "not_trading_because": status.get("trading_paused") or None,
        # 1.7.1: the broker's own figure, read once a minute; None = no good read in the last 3 minutes
        "buying_power_usd": None if power is None else round(power, 2),
        "buying_power_read_seconds_ago": None if age is None else int(age),
        "cash_usd": round(status["cash_usd"], 2), "invested_usd": round(status["invested_usd"], 2),
        "equity_usd": round(status["equity_usd"], 2), "lifetime_income_usd": round(status["lifetime_income_usd"], 2),
        "jacobs_limits": {"pot_usd_now": pot, "pot_is": pot_from,
                          "max_order_usd": float(owner.max_order_usd),
                          "max_orders_per_day": int(owner.max_orders_per_day)},
        "funds_allowed": list(owner.fund_symbols()),
        "single_companies_allowed": len(owner.stocks),  # 1.9.0: the count only; the list is long
        "positions": [{"fund": p["symbol"], "usd": p["value_usd"]} for p in status["positions"]][:12],
        "open_orders": len(status["open_orders"]), "waiting_for_jacobs_approval": len(status["pending_approvals"]),
        "next_rebalance": status["next_rebalance"], "next_trading_window": status["next_trading_window"],
        "index_core": status["index_core"],
    }


def build(runtime: Any, fleet: Any, post: Callable[[str], None] | None,
          room_post: Callable[[str, Any], bool] | None = None) -> partners.Partner | None:
    """Meowth's Partner object, or None when the shared folder is not available.

    1.9.3: `room_post(text, channel id)` (DiscordAdapter.room_notify) posts the room's talk in #meeting_room. The
    channel's id is read from the shared switches at every post (Zapp finds the channel by its name and writes
    it there), so nothing has to be set up for Meowth. No channel yet, or no Discord: the talk goes to Meowth's
    own channel as before."""
    engine = runtime.engine
    if external_actions_blocked() or engine.is_dry_run():
        folder: Path | None = runtime.paths.data / "fleet_rehearsal" / "partners"
    else:
        folder = partners.default_folder()
    if folder is None:
        return None
    model = getattr(fleet, "model", None)
    meter = getattr(fleet, "meter", None)

    def call(system: str, user: str) -> str | None:
        if model is None or meter is None:
            return None
        allow = getattr(meter, "allow_peer", None) or meter.allow
        if not allow():
            return None
        block = getattr(meter, "peer_spend", None)
        import contextlib

        with (block() if callable(block) else contextlib.nullcontext()):
            try:
                messages = [{"role": "user", "content": user}]
                chat = getattr(model, "chat", None)
                if chat is not None and callable(getattr(model, "_add_estimate", None)):
                    try:  # a longer answer than a chat reply: the JSON may carry a written-up proposal
                        result = chat.generate(system, messages, max_tokens=ANSWER_TOKENS)
                    finally:
                        model._add_estimate()
                else:
                    result = model(system, messages)
            except Exception as exc:
                log.warning("Meeting room: the model call failed (%s)", type(exc).__name__)
                meter.record(0, 0)
                return None
            try:
                meter.record(getattr(result, "input_tokens", 0), getattr(result, "output_tokens", 0))
            except ValueError:
                meter.record(0, 0)
        text = getattr(result, "text", None)
        return text if isinstance(text, str) else None

    def apply(values: dict) -> None:
        engine.partner_values = dict(values)
        log.info("Partner settings chosen (in force from the next monthly rebalance): %s",
                 ", ".join(f"{k}={v}" for k, v in values.items()) or "none (the owner's settings apply)")

    def say(text: str) -> None:
        if post is not None:
            post(text)
        else:
            log.info("Partner note (no Discord): %s", text[:300])

    def room(text: str) -> bool:
        channel = partners.room_channel(folder)
        return bool(channel) and room_post is not None and room_post(text, channel) is True

    return partners.Partner("Meowth", VOICE, call, lambda: knobs(engine, current_pot(runtime)[0]), apply,
                            lambda: desk(runtime), say,
                            folder=folder, log=log, room=room if room_post is not None else None)
