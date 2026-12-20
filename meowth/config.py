"""Configuration: a frozen dataclass, loaded from TOML and validated. Never written at run time
except to create a first config.toml with safe defaults in a new home folder."""

from __future__ import annotations

import dataclasses
import math
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MODES = ("practice", "live")
DEFAULT_ALLOWLIST = ("SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "IEF", "GLD", "DBC", "VNQ")
_MONEY_FIELDS = ("pot_cap_usd", "max_order_usd", "approval_threshold_usd", "min_trade_usd")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


POT_SOURCES = ("fixed", "buying_power")
# 1.8.0: the groups of the wide list and the setting that caps each of them
GROUP_LISTS = ("leveraged", "inverse", "crypto", "stocks")
GROUP_CAPS = {"leveraged": "max_leveraged_weight", "inverse": "max_inverse_weight", "crypto": "max_crypto_weight",
              "stocks": "max_stocks_weight"}
_WEIGHT_FIELDS = tuple(GROUP_CAPS.values()) + ("max_weight_per_stock",)


@dataclass(frozen=True)
class Config:
    mode: str = "practice"
    pot_cap_usd: float = 300.0
    max_order_usd: float = 150.0
    max_orders_per_day: int = 10
    approval_threshold_usd: float = 0.0
    allowlist: tuple[str, ...] = DEFAULT_ALLOWLIST
    top_n: int = 3
    sma_months: int = 10
    min_trade_usd: float = 5.0
    core_symbol: str = "SPY"
    core_weight: float = 0.0
    # From 1.1.0: chat in #break_room and #meowth (Claude Sonnet), with a hard monthly money cap.
    chat_model: str = "claude-sonnet-5-5"
    chat_monthly_cap_usd: float = 5.0
    chat_max_calls_per_day: int = 60
    chat_price_in_per_mtok: float = 2.0
    chat_price_out_per_mtok: float = 10.0
    # From 1.3.0: the most dollars of orders that may go out without the owner's approval per calendar
    # month. None (the key is absent) = twice pot_cap_usd. 0 = every order asks, whatever its size.
    hands_free_month_cap_usd: float | None = None
    # From 1.5.0: where the pot's size comes from. "fixed" = pot_cap_usd, as always. "buying_power" (live mode
    # only) = the money really in Meowth's own account (fleet_allocation.py: all of it by default since 1.5.1, or
    # a share of a pool when the owner chose the mix); pot_cap_usd then is the fallback when it cannot be worked out.
    pot_source: str = "fixed"
    # From 1.6.0: live mode only. True = Meowth may also work on the month's rebalance outside regular hours
    # (Robinhood's pre-market, after-hours and overnight sessions), with whole-share limit orders for the funds
    # Robinhood trades then. Everything else waits for regular hours. False (the default) = regular hours only.
    extended_hours: bool = False
    # From 1.6.1: True = a buy larger than max_order_usd is no longer refused: it is bought in pieces of at most
    # max_order_usd, one after the other (the next piece once the one before it has filled), also several on one day.
    # max_orders_per_day, the pot and every other limit still apply to each piece. False (default) = refused, as before.
    split_orders: bool = False
    # From 1.8.0: the wide list. Each list names symbols OF THE ALLOW-LIST that belong to a group. A group's
    # max_..._weight is the largest share that group may hold of the part of the pot that is not in the index
    # core; 0.0 (the default) = nothing of that group is ever bought. A symbol may be in more than one group
    # (a 2x Bitcoin fund is leveraged and crypto): every cap applies. All four lists empty and no families =
    # the rule of 1.7, unchanged.
    leveraged: tuple[str, ...] = ()   # funds that move 2x or 3x their index each day
    inverse: tuple[str, ...] = ()     # funds that rise when their index falls
    crypto: tuple[str, ...] = ()      # Bitcoin and Ether funds (also the inverse and 2x ones)
    stocks: tuple[str, ...] = ()      # single companies
    max_leveraged_weight: float = 0.0
    max_inverse_weight: float = 0.0
    max_crypto_weight: float = 0.0
    max_stocks_weight: float = 0.0
    max_weight_per_stock: float = 0.10  # the largest share for ONE company
    # 1.9.0: a company on the `stocks` list is left out of a month's ranking (never a reason to stop the
    # whole rebalance) when its last month-end close is below this price or its 13 months are not complete.
    min_stock_price: float = 5.0
    # 1.9.1: funds that may be too new to have 13 months of history. 1.9.2: such a fund is judged on the months it has
    # (held as it is with under 2 month-end closes) instead of stopping the rebalance. (A fund NOT on this list still stops it.)
    optional_funds: tuple[str, ...] = ()
    # 1.9.1: shares of an allow-listed symbol that appear in the account from outside (the owner transferred
    # them in) are taken into Meowth's books at the current price, so they count in the pot and the rule may
    # keep or sell them. Off = the old behaviour: such shares raise NEEDS_ATTENTION.
    adopt_transfers: bool = False
    # Symbols that are the same bet (an index fund and its 2x and 3x versions): only the strongest one is held.
    families: tuple[tuple[str, ...], ...] = ()

    # From 1.11.0: the quiet rebalance (drift.py). A share of the pot (0.01 = 1%); a difference between a holding
    # and its target that is smaller than this is left alone: a trim is not sold, a top-up is bought only from
    # money that is really free. Leaving a position, a new holding and larger differences are traded as always.
    # 0.0 (the default) = every difference of min_trade_usd or more is traded, as before 1.11.0.
    rebalance_band: float = 0.0

    def __post_init__(self) -> None:
        # A list is accepted for convenience (TOML arrays); anything else is left for validate().
        for name in ("allowlist", "optional_funds") + GROUP_LISTS:
            if isinstance(getattr(self, name), list):
                object.__setattr__(self, name, tuple(getattr(self, name)))
        if isinstance(self.families, list):
            object.__setattr__(
                self, "families", tuple(tuple(f) if isinstance(f, list) else f for f in self.families)
            )

    def fund_symbols(self) -> tuple[str, ...]:
        """1.9.0: the allow-list without the single companies (the symbols whose history must be whole)."""
        single = set(self.stocks)
        return tuple(symbol for symbol in self.allowlist if symbol not in single)

    def wide_rule(self) -> dict[str, Any] | None:
        """The arguments of strategy.wide_targets for these settings, or None when no group and no family is
        set (then the 1.7 rule applies exactly as before)."""
        if not any(getattr(self, name) for name in GROUP_LISTS) and not self.families:
            return None
        groups: dict[str, list[str]] = {}
        for name in GROUP_LISTS:
            for symbol in getattr(self, name):
                groups.setdefault(symbol, []).append(name)
        return {
            "groups": groups,
            "group_caps": {name: float(getattr(self, GROUP_CAPS[name])) for name in GROUP_LISTS},
            "symbol_caps": {"stocks": float(self.max_weight_per_stock)},
            "families": {symbol: family[0] for family in self.families for symbol in family},
        }

    def validate(self) -> None:
        """Raise ValueError unless every field is inside its documented domain. Zero caps are valid."""
        if not isinstance(self.mode, str) or self.mode not in MODES:
            raise ValueError(f"mode must be 'practice' or 'live', got {self.mode!r}")
        for name in _MONEY_FIELDS:
            value = getattr(self, name)
            if not _is_number(value):
                raise ValueError(f"{name} must be a number, got {value!r}")
            if not math.isfinite(float(value)):
                raise ValueError(f"{name} must be finite, got {value!r}")
            if value < 0:
                raise ValueError(f"{name} must be zero or more, got {value!r}")
        band = self.rebalance_band
        if isinstance(band, bool) or not _is_number(band) or not math.isfinite(float(band)) or not 0.0 <= band <= 0.25:
            raise ValueError(f"rebalance_band must be a number from 0.0 to 0.25 (a share of the pot), got {band!r}")
        if not _is_int(self.max_orders_per_day) or self.max_orders_per_day < 0:
            raise ValueError(f"max_orders_per_day must be a whole number of zero or more, got {self.max_orders_per_day!r}")
        if not isinstance(self.allowlist, tuple) or len(self.allowlist) == 0:
            raise ValueError("allowlist must be a non-empty list of upper-case symbols")
        for symbol in self.allowlist:
            if (
                not isinstance(symbol, str)
                or not symbol
                or symbol != symbol.strip()
                or symbol != symbol.upper()
                or not any(ch.isalpha() for ch in symbol)
                or symbol == "CASH"
            ):
                raise ValueError(f"allowlist entries must be non-empty upper-case symbols, got {symbol!r}")
        if len(set(self.allowlist)) != len(self.allowlist):
            raise ValueError("allowlist must not repeat a symbol")
        if not _is_int(self.top_n) or self.top_n < 1:
            raise ValueError(f"top_n must be a whole number of at least 1, got {self.top_n!r}")
        if not _is_int(self.sma_months) or self.sma_months < 2 or self.sma_months > 12:
            raise ValueError(f"sma_months must be a whole number from 2 to 12, got {self.sma_months!r}")
        if not _is_number(self.core_weight) or not math.isfinite(float(self.core_weight)):
            raise ValueError(f"core_weight must be a finite number from 0.0 to 1.0, got {self.core_weight!r}")
        if self.core_weight < 0.0 or self.core_weight > 1.0:
            raise ValueError(f"core_weight must be from 0.0 to 1.0, got {self.core_weight!r}")
        if not isinstance(self.core_symbol, str) or not self.core_symbol.strip() or self.core_symbol == "CASH":
            raise ValueError(f"core_symbol must be a non-empty symbol other than 'CASH', got {self.core_symbol!r}")
        if self.core_weight > 0 and self.core_symbol not in self.allowlist:
            raise ValueError(f"core_symbol {self.core_symbol!r} must be in allowlist when core_weight is above zero")
        if not isinstance(self.chat_model, str) or not self.chat_model.strip():
            raise ValueError(f"chat_model must be a non-empty model name, got {self.chat_model!r}")
        cap = self.chat_monthly_cap_usd
        if not _is_number(cap) or not math.isfinite(float(cap)) or cap < 0:
            raise ValueError(f"chat_monthly_cap_usd must be a finite number of zero or more (0 = chat off), got {cap!r}")
        for name in ("chat_price_in_per_mtok", "chat_price_out_per_mtok"):
            price = getattr(self, name)
            # A price of 0 would make every call free in the meter and switch the money cap off.
            if not _is_number(price) or not math.isfinite(float(price)) or price <= 0:
                raise ValueError(f"{name} must be a finite number above zero, got {price!r}")
        for name in GROUP_LISTS:
            members = getattr(self, name)
            if not isinstance(members, tuple):
                raise ValueError(f"{name} must be a list of symbols from the allowlist")
            for symbol in members:
                if symbol not in self.allowlist:
                    raise ValueError(f"{name}: {symbol!r} is not on the allowlist; add it there first or remove it here")
            if len(set(members)) != len(members):
                raise ValueError(f"{name} must not repeat a symbol")
        for name in _WEIGHT_FIELDS:
            value = getattr(self, name)
            if not _is_number(value) or not math.isfinite(float(value)) or value < 0.0 or value > 1.0:
                raise ValueError(f"{name} must be a number from 0.0 to 1.0, got {value!r}")
        floor = self.min_stock_price
        if not _is_number(floor) or not math.isfinite(float(floor)) or floor < 0:
            raise ValueError(f"min_stock_price must be a finite number of zero or more, got {floor!r}")
        if not isinstance(self.families, tuple):
            raise ValueError("families must be a list of lists of symbols")
        seen: set[str] = set()
        for family in self.families:
            if not isinstance(family, tuple) or len(family) < 2:
                raise ValueError(f"each family must list at least two symbols, got {family!r}")
            for symbol in family:
                if symbol not in self.allowlist:
                    raise ValueError(f"families: {symbol!r} is not on the allowlist")
                if symbol in seen:
                    raise ValueError(f"families: {symbol!r} is in more than one family")
                seen.add(symbol)
        if not isinstance(self.adopt_transfers, bool):
            raise ValueError(f"adopt_transfers must be true or false, got {self.adopt_transfers!r}")
        if not isinstance(self.optional_funds, tuple):
            raise ValueError("optional_funds must be a list of symbols from the allowlist")
        for symbol in self.optional_funds:
            if symbol not in self.allowlist:
                raise ValueError(f"optional_funds: {symbol!r} is not on the allowlist; add it there first or remove it here")
            if symbol in self.stocks:
                raise ValueError(f"optional_funds: {symbol!r} is on the stocks list; a company is optional already")
        if not isinstance(self.split_orders, bool):
            raise ValueError(f"split_orders must be true or false, got {self.split_orders!r}")
        if not isinstance(self.extended_hours, bool):
            raise ValueError(f"extended_hours must be true or false, got {self.extended_hours!r}")
        if self.pot_source not in POT_SOURCES:
            raise ValueError(f"pot_source must be 'fixed' or 'buying_power', got {self.pot_source!r}")
        ceiling = self.hands_free_month_cap_usd
        if ceiling is not None and (not _is_number(ceiling) or not math.isfinite(float(ceiling)) or ceiling < 0):
            raise ValueError(
                f"hands_free_month_cap_usd must be a finite number of zero or more (0 = always ask), got {ceiling!r}"
            )
        if not _is_int(self.chat_max_calls_per_day) or self.chat_max_calls_per_day < 0:
            raise ValueError(
                f"chat_max_calls_per_day must be a whole number of zero or more (0 = chat off), "
                f"got {self.chat_max_calls_per_day!r}"
            )


FIELD_NAMES = tuple(field.name for field in dataclasses.fields(Config))
_FLOAT_FIELDS = _MONEY_FIELDS + _WEIGHT_FIELDS + (
    "core_weight", "chat_monthly_cap_usd", "chat_price_in_per_mtok", "chat_price_out_per_mtok",
    "hands_free_month_cap_usd", "min_stock_price", "rebalance_band",
)


def load_config(path: str | os.PathLike) -> Config:
    """Read a TOML file whose top-level keys are Config field names; unknown keys raise ValueError."""
    name = Path(path).name
    with Path(path).open("rb") as handle:
        try:
            raw = tomllib.load(handle)
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(
                f"{name} cannot be read: {exc}. Open {name}, fix that line (numbers use a dot, text needs "
                "quotes) and start Meowth again."
            ) from exc
    unknown = sorted(set(raw) - set(FIELD_NAMES))
    if unknown:
        raise ValueError(f"{name}: unknown config key(s): {', '.join(unknown)}. Remove or correct them.")
    values: dict[str, Any] = {}
    for key, value in raw.items():
        if key == "allowlist":
            if not isinstance(value, list):
                raise ValueError(f"{name}: allowlist must be an array of symbols")
            value = tuple(value)
        elif key in GROUP_LISTS or key == "optional_funds":
            if not isinstance(value, list):
                raise ValueError(f"{name}: {key} must be an array of symbols")
            value = tuple(value)
        elif key == "families":
            if not isinstance(value, list) or not all(isinstance(family, list) for family in value):
                raise ValueError(f"{name}: families must be an array of arrays of symbols")
            value = tuple(tuple(family) for family in value)
        elif key in _FLOAT_FIELDS:
            if not _is_number(value):
                raise ValueError(f"{name}: {key} must be a number, got {value!r}")
            value = float(value)
        values[key] = value
    cfg = Config(**values)
    try:
        cfg.validate()
    except ValueError as exc:
        raise ValueError(f"{name}: {exc}") from exc
    return cfg


def unreachable_settings(cfg: Config) -> list[str]:
    """Plain-language notes about settings that can never be carried out together.

    Pure. The per-order cap is a hard refusal (orders are never split or clipped), so a target
    larger than max_order_usd can never be bought from cash. An empty list means no conflict.
    """
    notes: list[str] = []
    pot = float(cfg.pot_cap_usd)
    cap = float(cfg.max_order_usd)
    if pot <= 0:
        return ["pot_cap_usd is 0, so Meowth will not buy anything."]
    if cap <= 0:
        return ["max_order_usd is 0, so Meowth will not buy anything."]
    if cfg.max_orders_per_day <= 0:
        notes.append("max_orders_per_day is 0, so Meowth will not place any order.")
    slot = (1.0 - float(cfg.core_weight)) * pot / cfg.top_n
    core = float(cfg.core_weight) * pot
    if getattr(cfg, "split_orders", False):  # 1.6.1: a larger target is bought in pieces, so the cap blocks nothing
        if cfg.min_trade_usd > cap:
            notes.append("min_trade_usd is above max_order_usd, so no buy can ever be both large enough and allowed.")
        return notes
    if slot > cap + 1e-9:
        notes.append(
            f"Each momentum fund is meant to get {slot:.2f} USD (pot_cap_usd {pot:.2f} over top_n {cfg.top_n}), "
            f"but max_order_usd is {cap:.2f}: those buys will always be refused. Raise max_order_usd to at least "
            f"{slot:.2f}, or lower pot_cap_usd, or raise top_n."
        )
    if core > 0 and core + slot > cap + 1e-9:
        if core > cap + 1e-9:
            notes.append(
                f"The index core is meant to hold {core:.2f} USD of {cfg.core_symbol} (core_weight "
                f"{float(cfg.core_weight):.2f} of pot_cap_usd {pot:.2f}), but max_order_usd is {cap:.2f}: that buy "
                f"will always be refused. Raise max_order_usd to at least {core + slot:.2f}, or lower core_weight."
            )
        else:
            notes.append(
                f"When {cfg.core_symbol} is also a momentum fund its target is {core + slot:.2f} USD, above "
                f"max_order_usd {cap:.2f}: that buy will be refused. Raise max_order_usd to at least {core + slot:.2f}."
            )
    if cfg.min_trade_usd > cap:
        notes.append("min_trade_usd is above max_order_usd, so no buy can ever be both large enough and allowed.")
    return notes


DEFAULT_CONFIG_TOML = """\
# Meowth settings. Meowth only reads this file; it never changes it.
# After editing, restart Meowth (restart_meowth.bat).

# "practice" = pretend money at real prices (safe default).
# "live" = real orders in your dedicated Robinhood agent account. Live also needs a file
# named LIVE_OK in this folder and an account that Robinhood marks as allowed for agents.
mode = "practice"

# The most money Meowth may have invested at any time, in dollars. 0 blocks all buying.
pot_cap_usd = 300.0

# The largest single buy order, in dollars. 0 blocks all buying.
max_order_usd = 150.0

# The most orders Meowth may place in one day. 0 blocks all orders.
max_orders_per_day = 10

# Orders of this many dollars or more wait for your Approve. 0.0 = every order needs approval.
approval_threshold_usd = 0.0

# Hands-free ceiling: the most dollars of orders that may go out WITHOUT your Approve in one
# calendar month. Past it, Meowth asks again. Leave the line out for twice pot_cap_usd (one full
# change of holdings); 0 = always ask. It only matters when approval_threshold_usd is above 0.
# hands_free_month_cap_usd = 600.0

# Where the pot's size comes from (1.5.0). "fixed" = pot_cap_usd above. "buying_power" = in LIVE mode
# the pot is all the money really in Meowth's own Robinhood account (an optional ceiling, or a mix
# with Zapp instead, is set in the window, page Money); pot_cap_usd is then only the fallback.
# Practice mode always uses pot_cap_usd.
# pot_source = "buying_power"

# The only funds Meowth may buy.
allowlist = ["SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "IEF", "GLD", "DBC", "VNQ"]

# The rule: hold the top_n funds by momentum that are above their sma_months average.
top_n = 3
sma_months = 10

# Differences smaller than this many dollars are not traded.
min_trade_usd = 5.0

# The quiet rebalance (1.11.0): a share of the pot (0.01 = 1%). A holding that is off its target by less than
# this is left alone: no trim is sold, and a top-up is bought only from money that is really free.
# 0.0 = every difference of min_trade_usd or more is traded.
rebalance_band = 0.0

# share of the pot that simply holds the S&P 500 fund for good; 0.0 = none
core_symbol = "SPY"
core_weight = 0.0

# Live mode only. true = Meowth may also work on the month's rebalance outside regular hours (Robinhood's
# pre-market, after-hours and overnight sessions) with whole-share limit orders, for the funds Robinhood
# trades then; everything else waits for 9:30 New York time. false = regular hours only.
extended_hours = false

# true = a buy larger than max_order_usd is bought in pieces of at most max_order_usd, one after the other
# (also several on one day); every other limit applies to each piece. false = such a buy is refused.
split_orders = false

# Chat in #break_room and #meowth (needs ANTHROPIC_API_KEY in .env). Chat never trades.
# The most chat may cost on your Anthropic account per calendar month (UTC), in dollars.
# 0 switches chat off. The month can end above it by at most one reply (about 2 cents).
chat_monthly_cap_usd = 5.0
# The most chat model calls per day (UTC). 0 switches chat off.
chat_max_calls_per_day = 60
# The chat model and its prices in dollars per million tokens (used to count the spend).
chat_model = "claude-sonnet-5-5"
chat_price_in_per_mtok = 2.0
chat_price_out_per_mtok = 10.0
"""


def ensure_config(path: str | os.PathLike) -> bool:
    """Create config.toml with safe defaults when it does not exist. Returns True when created."""
    target = Path(path)
    if target.exists():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(DEFAULT_CONFIG_TOML)
    except FileExistsError:
        return False
    return True
