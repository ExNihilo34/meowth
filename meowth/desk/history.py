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


# ------------------------------------------------------------------------------------------- other settings

FUNDS, AVERAGES = (1, 2, 3, 4, 5), (6, 8, 10, 12)
OTHER_COLUMNS = ("Funds held", "Average over", "Growth a year", "Worst fall", "Earlier half", "Later half")


@dataclass(frozen=True)
class Other:
    """The same rule with other settings. `early`, `late`: growth a year minus that of the S&P 500 in each half."""

    funds: int
    months: int
    per_year: float
    fall: float
    early: float
    late: float


@dataclass(frozen=True)
class Others:
    rows: tuple[Other, ...]
    market: float
    market_fall: float
    middle: date


@lru_cache(maxsize=1)
def others() -> Others:
    """All of them, a few seconds of work: call it on a worker thread."""
    rows, market, fall, middle = [], 0.0, 0.0, date.min
    for funds in FUNDS:
        for months in AVERAGES:
            path: list[tuple[str, float, float]] = []
            report = run_backtest(top_n=funds, sma_months=months, path=path)
            half, end = len(path) // 2, len(path) - 1

            def ahead(first: int, last: int) -> float:
                mine, theirs = (path[last][k] / path[first][k] for k in (1, 2))
                return mine ** (12 / (last - first)) - theirs ** (12 / (last - first))

            rows.append(Other(funds, months, report["cagr"], report["max_drawdown"], ahead(0, half), ahead(half, end)))
            market, middle = report["benchmark_cagr"], date.fromisoformat(path[half][0])
            fall = record.worst_drop([(date.fromisoformat(day), value - 1) for day, _rule, value in path])[0]
    return Others(tuple(rows), market, fall, middle)


def other_rows(found: Others) -> list[tuple[model.Cell, ...]]:
    return [((f"{row.funds}" + ("  (drawn above)" if (row.funds, row.months) == (3, 10) else ""), row.funds),
             (f"{row.months} months", row.months), (record.percent(row.per_year), row.per_year), (record.percent(row.fall), row.fall),
             (f"{row.early * 100:+.1f} points", row.early), (f"{row.late * 100:+.1f} points", row.late)) for row in found.rows]


def other_words(found: Others) -> str:
    """What the table shows, counted, not remembered."""
    def side(values: list[float]) -> str:
        won = sum(1 for value in values if value > 0)
        return "all of them were ahead" if won == len(values) else "all of them were behind" if won == 0 else f"{won} of {len(values)} were ahead"

    grew, falls = [row.per_year for row in found.rows], [row.fall for row in found.rows]
    turn = f"{found.middle:%B %Y}"
    return (f"The same rule with {len(found.rows)} different settings grew {record.percent(min(grew))} to {record.percent(max(grew))} a year "
            f"(S&P 500 {record.percent(found.market)}), with worst falls of {record.percent(max(falls))} to {record.percent(min(falls))} "
            f"(S&P 500 {record.percent(found.market_fall)}). Until {turn}, next to the S&P 500, {side([row.early for row in found.rows])}; "
            f"since then, {side([row.late for row in found.rows])}. The last two columns give the gap a year in each half. Do not pick the "
            "best line: small differences here are luck, and a rule that looks best in the past is rarely the best afterwards.")


# ------------------------------------------------------------------------------------------- the share kept in the S&P 500

SHARE_COLUMNS = ("Always in the S&P 500", "Growth a year", "Worst fall", "Later half: growth a year", "Later half: worst fall")


@dataclass(frozen=True)
class Share:
    name: str
    order: float
    per_year: float
    fall: float
    late: float  # growth a year in the later half
    late_fall: float


def _share(name: str, order: float, line: list[tuple[date, float]]) -> Share:
    half, end = len(line) // 2, len(line) - 1  # the same halves as in others()

    def pace(first: int) -> float:
        return (line[end][1] / line[first][1]) ** (12 / (end - first)) - 1

    return Share(name, order, pace(0), record.worst_drop(growth(line))[0], pace(half), record.worst_drop(growth(line[half:]))[0])


@lru_cache(maxsize=1)
def shares() -> tuple[Share, ...]:
    """The plain rule with each fixed share in the S&P 500, and the S&P 500 alone."""
    rows = [_share(f"{core:.0%}" + (", the plain rule" if core == 0 else ""), core, replay(core).rule) for core in CORES]
    return (*rows, _share("100%, only the S&P 500", 1.0, replay(0.0).market))


def share_rows(found: tuple[Share, ...]) -> list[tuple[model.Cell, ...]]:
    return [((row.name, row.order), *((record.percent(n), n) for n in (row.per_year, row.fall, row.late, row.late_fall))) for row in found]


def share_words(found: tuple[Share, ...], middle: date) -> str:
    plain, market = found[0], found[-1]
    return (f"The setting core_weight (the index core dial in the user guide) keeps a fixed share of the pot in the S&P 500 and gives the rest to the rule. Since "
            f"{middle:%B %Y} the plain rule grew {record.percent(plain.late)} a year with a worst fall of {record.percent(plain.late_fall)}; "
            f"the S&P 500 grew {record.percent(market.late)} with {record.percent(market.late_fall)}. A larger share moves the result towards "
            "the S&P 500, its falls included. Which of the two you prefer is your choice; this page changes nothing.")
