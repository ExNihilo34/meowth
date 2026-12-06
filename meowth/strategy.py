"""The trading rule: monthly momentum with a trend filter, plus the optional index core.

1.8.0 adds wide_targets: the same rule on a wide list (sector, international, Bitcoin, inverse and leveraged
funds, single stocks) with a cap per group. The 1.7 function is unchanged.

Pure functions, no I/O. The rule is fixed by the contract; Meowth never changes it at run time.
"""

from __future__ import annotations

import math
from typing import Mapping, Sequence

CASH = "CASH"
MIN_CLOSES = 13
MIN_SHORT_CLOSES = 2  # 1.9.2: a fund named in short_ok is judged on what it has, from two month-end closes up
_LOOKBACKS = (1, 3, 6, 12)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _clean_closes(closes: object, min_closes: int = MIN_CLOSES) -> list[float] | None:
    """The closes as floats when the series is rankable, else None."""
    if isinstance(closes, (str, bytes)) or not isinstance(closes, Sequence):
        return None
    if len(closes) < min_closes:
        return None
    cleaned: list[float] = []
    for close in closes:
        if isinstance(close, bool) or not isinstance(close, (int, float)):
            return None
        number = float(close)
        if not math.isfinite(number) or number <= 0:
            return None
        cleaned.append(number)
    return cleaned


def momentum_score(closes: Sequence[float]) -> float:
    """Mean of the 1, 3, 6 and 12-month simple returns of a clean close series.

    1.9.2: a series shorter than 13 closes (a young fund) uses the mean of the returns it has: with 5 closes
    that is the 1 and 3-month returns. With 13 or more closes the result is what it always was.
    """
    last = closes[-1]
    usable = [months for months in _LOOKBACKS if months < len(closes)]
    if not usable:
        return float("nan")
    return sum(last / closes[-1 - months] - 1.0 for months in usable) / len(usable)


def momentum_trend_targets(
    month_end_closes: Mapping[str, Sequence[float]],
    top_n: int = 3,
    sma_months: int = 10,
    short_ok: Sequence[str] = (),
) -> dict[str, float]:
    """Target weights for the coming month.

    1.9.2: a symbol named in short_ok is ranked with as few as two closes, on the history it has (its trend
    test uses the closes it has, up to sma_months).

    Each list holds month-end closes, oldest first. A symbol needs at least 13 closes, all finite
    and above zero, to be ranked. The top_n symbols by score (ties: symbol name ascending) each
    get 1/top_n when the last close is strictly above the mean of the last sma_months closes;
    otherwise that share goes to 'CASH'. Missing slots also go to 'CASH'.
    """
    if not _is_int(top_n) or top_n < 1:
        raise ValueError("top_n must be an integer of at least 1")
    if not _is_int(sma_months) or sma_months < 2 or sma_months > 12:
        raise ValueError("sma_months must be an integer from 2 to 12")
    if not isinstance(month_end_closes, Mapping):
        raise ValueError("month_end_closes must map symbols to lists of closes")

    short = frozenset(short_ok or ())
    ranked: list[tuple[float, str, list[float]]] = []
    for symbol, closes in month_end_closes.items():
        if not isinstance(symbol, str) or not symbol or symbol == CASH:
            continue
        cleaned = _clean_closes(closes, MIN_SHORT_CLOSES if symbol in short else MIN_CLOSES)
        if cleaned is None:
            continue
        score = momentum_score(cleaned)
        if not math.isfinite(score):
            continue
        ranked.append((score, symbol, cleaned))
    ranked.sort(key=lambda item: (-item[0], item[1]))

    weights: dict[str, float] = {}
    invested_slots = 0
    for _score, symbol, cleaned in ranked[:top_n]:
        window = cleaned[-sma_months:]
        if cleaned[-1] > sum(window) / len(window):
            weights[symbol] = 1.0 / top_n
            invested_slots += 1
    weights[CASH] = (top_n - invested_slots) / top_n
    return weights


def wide_targets(
    month_end_closes: Mapping[str, Sequence[float]],
    top_n: int = 3,
    sma_months: int = 10,
    groups: Mapping[str, Sequence[str]] | None = None,
    group_caps: Mapping[str, float] | None = None,
    symbol_caps: Mapping[str, float] | None = None,
    families: Mapping[str, str] | None = None,
    min_piece: float = 0.02,
    short_ok: Sequence[str] = (),
) -> dict[str, float]:
    """1.8.0: the same momentum-and-trend rule on a wide list, with caps per group of symbols.

    Symbols are ranked by momentum_score exactly as in momentum_trend_targets. Walking down the ranking, each
    symbol is offered a piece of the pot: one slot (1/top_n), or less when a cap of one of its groups leaves
    less, or when less than a slot of the pot is left. A symbol above its sma_months average is held with that
    piece; one below it sends the piece to 'CASH' (as before, a weak leader is not replaced). The walk ends
    when the whole pot is handed out.

    groups: {symbol: [group, ...]} (a symbol in no group has no cap). group_caps: {group: largest share of the pot
    for all symbols of that group together}. symbol_caps: {group: largest share for ONE symbol of that group}.
    families: {symbol: family}; only the highest-ranked symbol of a family is taken (a fund and its 2x and 3x
    versions are one bet, not three). A piece smaller than min_piece is not worth an order: that symbol is skipped.

    With no groups, caps or families the result is the same as momentum_trend_targets.

    1.9.2: short_ok names the symbols (young funds) that are ranked with as few as two closes, see momentum_score.
    """
    if not _is_int(top_n) or top_n < 1:
        raise ValueError("top_n must be an integer of at least 1")
    if not _is_int(sma_months) or sma_months < 2 or sma_months > 12:
        raise ValueError("sma_months must be an integer from 2 to 12")
    if not isinstance(month_end_closes, Mapping):
        raise ValueError("month_end_closes must map symbols to lists of closes")
    groups = dict(groups or {})
    families = dict(families or {})
    per_symbol = dict(symbol_caps or {})
    left = dict(group_caps or {})
    for name, cap in list(left.items()) + list(per_symbol.items()):
        if isinstance(cap, bool) or not isinstance(cap, (int, float)) or not math.isfinite(float(cap)) or cap < 0 or cap > 1:
            raise ValueError(f"the cap for group {name!r} must be a number from 0.0 to 1.0")
    if isinstance(min_piece, bool) or not isinstance(min_piece, (int, float)) or not 0 <= min_piece <= 1:
        raise ValueError("min_piece must be a number from 0.0 to 1.0")

    short = frozenset(short_ok or ())
    ranked: list[tuple[float, str, list[float]]] = []
    for symbol, closes in month_end_closes.items():
        if not isinstance(symbol, str) or not symbol or symbol == CASH:
            continue
        cleaned = _clean_closes(closes, MIN_SHORT_CLOSES if symbol in short else MIN_CLOSES)
        if cleaned is None:
            continue
        score = momentum_score(cleaned)
        if not math.isfinite(score):
            continue
        ranked.append((score, symbol, cleaned))
    ranked.sort(key=lambda item: (-item[0], item[1]))

    slot = 1.0 / top_n
    budget = 1.0
    cash = 0.0
    weights: dict[str, float] = {}
    taken: set[str] = set()
    for _score, symbol, cleaned in ranked:
        if budget <= 1e-9:
            break
        family = families.get(symbol, symbol)
        if family in taken:
            continue
        member_of = tuple(groups.get(symbol, ()))
        limits = [slot, budget]
        limits += [float(per_symbol[group]) for group in member_of if group in per_symbol]
        limits += [float(left[group]) for group in member_of if group in left]
        piece = min(limits)
        if piece < min_piece - 1e-12:
            continue
        taken.add(family)
        budget -= piece
        window = cleaned[-sma_months:]
        if cleaned[-1] > sum(window) / len(window):
            weights[symbol] = piece
            for group in member_of:
                if group in left:
                    left[group] = max(0.0, float(left[group]) - piece)
        else:
            cash += piece
    weights[CASH] = cash + max(budget, 0.0)
    if weights[CASH] < 1e-12:
        weights[CASH] = 0.0
    return weights


def blend_with_core(targets: Mapping[str, float], core_symbol: str, core_weight: float) -> dict[str, float]:
    """Mix a permanent index-core holding into a set of target weights.

    Every weight (including 'CASH') is multiplied by (1 - core_weight), then core_weight is added
    to core_symbol. The argument is not modified. The result always has 'CASH' and, besides it,
    only symbols with a weight above zero.
    """
    if not isinstance(core_symbol, str) or not core_symbol.strip() or core_symbol == CASH:
        raise ValueError("core_symbol must be a non-empty symbol other than 'CASH'")
    if isinstance(core_weight, bool) or not isinstance(core_weight, (int, float)):
        raise ValueError("core_weight must be a number from 0.0 to 1.0")
    core = float(core_weight)
    if not math.isfinite(core) or core < 0.0 or core > 1.0:
        raise ValueError("core_weight must be a finite number from 0.0 to 1.0")
    if not isinstance(targets, Mapping):
        raise ValueError("targets must map symbols to weights")

    scale = 1.0 - core
    blended: dict[str, float] = {}
    for symbol, weight in targets.items():
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not math.isfinite(float(weight)):
            raise ValueError(f"weight for {symbol!r} must be a finite number")
        blended[symbol] = float(weight) * scale
    if core > 0.0:
        blended[core_symbol] = blended.get(core_symbol, 0.0) + core
    cash = blended.pop(CASH, 0.0)
    result = {symbol: weight for symbol, weight in blended.items() if weight > 0.0}
    result[CASH] = cash if cash > 0.0 else 0.0
    return result
