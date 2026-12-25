"""2.2.0: the monthly ranking in words: what every candidate scored and why it is held or not.

This file only explains. The orders come from strategy.py; explain() walks the same list in the same order, and the tests
hold its weights equal to the rule's own on thousands of made-up markets. No I/O, and nothing here can reach an order.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from .strategy import CASH, MIN_CLOSES, MIN_SHORT_CLOSES, _LOOKBACKS, _clean_closes, momentum_score

GROUP_WORDS = {"leveraged": "leveraged funds", "inverse": "inverse funds", "crypto": "crypto funds", "stocks": "single stocks"}


def _returns(closes: Sequence[float]) -> dict[str, float | None]:
    return {str(m): closes[-1] / closes[-1 - m] - 1.0 if m < len(closes) else None for m in _LOOKBACKS}


def _group(name: str) -> str:
    return GROUP_WORDS.get(name, name)


def explain(
    month_end_closes: Mapping[str, Sequence[float]],
    top_n: int,
    sma_months: int,
    short_ok: Sequence[str] = (),
    wide: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """{"rows": best score first, "weights": the rule's weights, "unranked": symbols without a usable history}.

    `wide` = Config.wide_rule(): caps per group and families, or None for the plain rule. A row is {rank, symbol, score,
    returns, average, last, above, weight, outcome, why}; outcome is "held", "cash" or "out".
    """
    wide = dict(wide or {})
    groups, families = dict(wide.get("groups") or {}), dict(wide.get("families") or {})
    per_symbol, left = dict(wide.get("symbol_caps") or {}), dict(wide.get("group_caps") or {})
    caps, min_piece = dict(left), 0.02 if wide else 0.0
    short = frozenset(short_ok or ())
    ranked: list[tuple[float, str, list[float]]] = []
    unranked: list[str] = []
    for symbol, closes in month_end_closes.items():
        if not isinstance(symbol, str) or not symbol or symbol == CASH:
            continue
        clean = _clean_closes(closes, MIN_SHORT_CLOSES if symbol in short else MIN_CLOSES)
        score = momentum_score(clean) if clean is not None else float("nan")
        if math.isfinite(score):
            ranked.append((score, symbol, clean))
        else:
            unranked.append(symbol)
    ranked.sort(key=lambda item: (-item[0], item[1]))

    slot, budget, cash = 1.0 / top_n, 1.0, 0.0
    weights: dict[str, float] = {}
    taken: dict[str, str] = {}
    rows = []
    for rank, (score, symbol, closes) in enumerate(ranked, 1):
        window = closes[-sma_months:]
        average = sum(window) / len(window)
        above = closes[-1] > average
        weight, outcome = 0.0, "out"
        family = families.get(symbol, symbol)
        members = tuple(groups.get(symbol, ()))
        limits = [slot, budget] + [float(per_symbol[g]) for g in members if g in per_symbol]
        limits += [float(left[g]) for g in members if g in left]
        piece = min(limits)
        if family in taken:
            why = f"same bet as {taken[family]}, which ranks higher"
        elif budget <= 1e-9:
            why = "ranked below the last place: the whole pot was already given out"
        elif piece < min_piece - 1e-12:
            full = next((g for g in members if g in left and float(left[g]) <= piece + 1e-12), None)
            barred = next((g for g in members if float(per_symbol.get(g, 1.0)) <= 1e-12), None)
            if barred is not None:
                why = f"your settings allow no {_group(barred)}"
            elif full is None:
                why = "its share would be too small to be worth an order"
            elif caps[full] <= 1e-12:
                why = f"your settings allow no {_group(full)}"
            else:
                why = f"your limit of {caps[full]:.0%} for {_group(full)} is used up"
        else:
            taken[family] = symbol
            budget -= piece
            if above:
                weight, outcome = piece, "held"
                weights[symbol] = piece
                for g in members:
                    if g in left:
                        left[g] = max(0.0, float(left[g]) - piece)
                why = f"picked: {piece:.1%} of the pot"
                if piece < slot - 1e-9:
                    why += ", less than a full place because of a limit"
            else:
                cash += piece
                outcome = "cash"
                why = f"strong enough, but below its {len(window)}-month average: its {piece:.1%} stays in cash"
        rows.append({
            "rank": rank, "symbol": symbol, "score": score, "returns": _returns(closes), "last": closes[-1],
            "average": average, "above": above, "weight": weight, "outcome": outcome, "why": why,
        })
    weights[CASH] = max(cash + max(budget, 0.0), 0.0)
    return {"rows": rows, "weights": weights, "unranked": sorted(unranked)}
