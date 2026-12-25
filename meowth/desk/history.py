"""The rule over the price history that ships with Meowth, in words and figures. No Qt, no network, no settings touched.

This replays the plain rule on ten index funds. It is not a replay of the owner's own list, and the page says so.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache

from ..backtest import run_backtest
from ..util import money
from . import model, record

START = 100.0  # "$100 became ..."
CORES = (0.0, 0.25, 0.5, 0.75)
FIVE_YEARS = 60


@dataclass(frozen=True)
class Long:
    core: float
    rule: list[tuple[date, float]] = field(default_factory=list)  # value of $100
    market: list[tuple[date, float]] = field(default_factory=list)
    per_year: tuple[float, float] = (0.0, 0.0)


@lru_cache(maxsize=8)
def replay(core: float = 0.0) -> Long:
    path: list[tuple[str, float, float]] = []
    report = run_backtest(core_weight=core, path=path)
    days = [date.fromisoformat(day) for day, _r, _m in path]
    return Long(core, [(d, START * p[1]) for d, p in zip(days, path)], [(d, START * p[2]) for d, p in zip(days, path)],
                (report["cagr"], report["benchmark_cagr"]))


def growth(line: list[tuple[date, float]]) -> list[tuple[date, float]]:
    return [(day, value / line[0][1] - 1) for day, value in line] if line else []


def years(done: Long) -> list[tuple[int, float, float, bool]]:
    """(year, rule, S&P 500, whole year?) newest first."""
    out, before = [], (done.rule[0], done.market[0])
    for number, point in enumerate(done.rule):
        last_of_year = number + 1 == len(done.rule) or done.rule[number + 1][0].year != point[0].year
        if not last_of_year:
            continue
        if number:
            whole = point[0].month == 12 and before[0][0].month == 12
            out.append((point[0].year, point[1] / before[0][1] - 1, done.market[number][1] / before[1][1] - 1, whole))
        before = (point, done.market[number])
    return out[::-1]


def five_year_wins(done: Long) -> tuple[int, int]:
    """(stretches of five years in which the rule ended ahead, all such stretches)."""
    pairs = list(zip(done.rule, done.market))
    spans = [(a, b) for a, b in zip(pairs, pairs[FIVE_YEARS:])]
    return sum(1 for a, b in spans if b[0][1] / a[0][1] > b[1][1] / a[1][1]), len(spans)


def tiles(done: Long) -> list[tuple[str, str, str]]:
    mine, theirs = record.worst_drop(growth(done.rule))[0], record.worst_drop(growth(done.market))[0]
    won, spans = five_year_wins(done)
    return [
        ("$100 became", f"{money(done.rule[-1][1]).split('.')[0]}  (S&P {money(done.market[-1][1]).split('.')[0]})", ""),
        ("Growth a year", f"{record.percent(done.per_year[0])}  (S&P {record.percent(done.per_year[1])})", ""),
        ("Worst fall", f"{record.percent(mine)}  (S&P {record.percent(theirs)})", ""),
        ("Ahead after 5 years", f"{won / spans:.0%} of the time" if spans else "not known", ""),
    ]


def words(done: Long, own_core: float | None) -> str:
    drop, top, bottom = record.worst_drop(growth(done.market))
    mine = dict(growth(done.rule))
    fall = (1 + mine[bottom]) / (1 + mine[top]) - 1 if top and bottom else 0.0
    text = (f"The plain rule on ten index funds, month by month from {done.rule[0][0]:%B %Y} to {done.rule[-1][0]:%B %Y}, trading "
            "costs included, taxes not; money out of the market earns what short government bonds (SHY) paid. This is a replay, not your account: your own list, limits and fills differ, falls inside a "
            "month do not show, and the past does not promise anything.")
    text += (f" In the worst stretch of the S&P 500 ({model.day_words(top, True)} to {model.day_words(bottom, True)}: "
             f"{record.percent(drop)}) the rule did {record.percent(fall)}. The price of that protection: it falls behind in many good years.")
    if done.core > 0:
        text += f" Shown with {done.core:.0%} always in the S&P 500."
    if own_core is not None:
        text += f" Your setting (core_weight) is {own_core:.0%}; these buttons only change the picture."
    return text


YEAR_COLUMNS = ("Year", "Rule", "S&P 500", "Difference")


def year_rows(done: Long) -> list[tuple[model.Cell, ...]]:
    return [((f"{year}" + ("" if whole else " (part)"), year), (record.percent(rule), rule), (record.percent(market), market),
             (f"{(rule - market) * 100:+.1f} points", rule - market)) for year, rule, market, whole in years(done)]
