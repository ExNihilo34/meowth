"""Offline backtest: `python -m meowth.backtest`.

Reads only the bundled meowth/data/monthly_closes.csv. Each month-end it applies
momentum_trend_targets to the ten allow-listed funds using closes up to and including that month,
holds the resulting weights during the FOLLOWING month (cash earns SHY's return), charges
5 basis points per dollar traded, and writes backtest_report.json in the current directory.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from .config import DEFAULT_ALLOWLIST, Config
from .data import BUNDLED_CSV, CASH_PROXY, read_monthly_csv
from .strategy import CASH, MIN_CLOSES, blend_with_core, momentum_trend_targets

COST_PER_DOLLAR = 0.0005
BENCHMARK = "SPY"
REPORT_NAME = "backtest_report.json"


def _series_until(values: list[float | None], end: int) -> list[float]:
    """Closes from the fund's first month up to index `end` (inclusive); gaps become NaN."""
    window = values[: end + 1]
    start = next((i for i, value in enumerate(window) if value is not None), None)
    if start is None:
        return []
    return [value if value is not None else math.nan for value in window[start:]]


def run_backtest(
    csv_path: Path = BUNDLED_CSV,
    allowlist: tuple[str, ...] = DEFAULT_ALLOWLIST,
    top_n: int = 3,
    sma_months: int = 10,
    core_symbol: str = BENCHMARK,
    core_weight: float = 0.0,
    path: list | None = None,
) -> dict:
    """Replay the rule over the monthly history and return the report as a dict.

    2.4.0: `path`, when given, receives (date, value of the rule, value of the benchmark) for every month, from 1.0.
    """
    dates, columns = read_monthly_csv(Path(csv_path))
    for needed in (BENCHMARK, CASH_PROXY):
        if needed not in columns:
            raise ValueError(f"{needed} is missing from {csv_path}")
    if core_weight > 0 and core_symbol not in allowlist:
        raise ValueError("core_symbol must be in the allow-list when core_weight is above zero")

    def monthly_return(symbol: str, index: int) -> float:
        before, after = columns[symbol][index - 1], columns[symbol][index]
        if before is None or after is None:
            raise ValueError(f"{symbol} has no price for {dates[index]}")
        return after / before - 1.0

    # The first decision needs 13 closes of the oldest funds; its weights are held the month after.
    first_decision = MIN_CLOSES - 1
    value = 1.0
    benchmark_value = 1.0
    peak = 1.0
    max_drawdown = 0.0
    held: dict[str, float] = {CASH: 1.0}
    excess: list[float] = []
    turnover_total = 0.0
    months_invested = 0
    if path is not None:
        path.append((dates[first_decision], value, benchmark_value))

    for index in range(first_decision, len(dates) - 1):
        closes = {symbol: _series_until(columns[symbol], index) for symbol in allowlist if symbol in columns}
        targets = blend_with_core(momentum_trend_targets(closes, top_n, sma_months), core_symbol, core_weight)

        symbols = set(held) | set(targets)
        turnover = sum(abs(targets.get(s, 0.0) - held.get(s, 0.0)) for s in symbols if s != CASH)
        cost = turnover * COST_PER_DOLLAR
        turnover_total += turnover

        cash_return = monthly_return(CASH_PROXY, index + 1)
        gross = sum(
            weight * (cash_return if symbol == CASH else monthly_return(symbol, index + 1))
            for symbol, weight in targets.items()
        )
        net = (1.0 - cost) * (1.0 + gross) - 1.0
        value *= 1.0 + net
        benchmark_value *= 1.0 + monthly_return(BENCHMARK, index + 1)
        excess.append(net - cash_return)
        if path is not None:
            path.append((dates[index + 1], value, benchmark_value))
        if any(symbol != CASH and weight > 0 for symbol, weight in targets.items()):
            months_invested += 1

        peak = max(peak, value)
        max_drawdown = min(max_drawdown, value / peak - 1.0)

        # Weights drift with returns during the month; next month's trades start from the drifted mix.
        drifted = {
            symbol: weight * (1.0 + (cash_return if symbol == CASH else monthly_return(symbol, index + 1)))
            for symbol, weight in targets.items()
        }
        total = sum(drifted.values())
        held = {symbol: weight / total for symbol, weight in drifted.items()} if total > 0 else {CASH: 1.0}

    months = len(excess)
    if months == 0:
        raise ValueError("not enough history for a backtest")
    years = months / 12.0
    mean = sum(excess) / months
    variance = sum((x - mean) ** 2 for x in excess) / (months - 1) if months > 1 else 0.0
    deviation = math.sqrt(variance)
    return {
        "cagr": value ** (1.0 / years) - 1.0,
        "max_drawdown": max_drawdown,
        "sharpe": (mean / deviation) * math.sqrt(12.0) if deviation > 0 else 0.0,
        "benchmark_cagr": benchmark_value ** (1.0 / years) - 1.0,
        "months": months,
        "final_value": value,
        "benchmark_final_value": benchmark_value,
        "average_monthly_turnover": turnover_total / months,
        "months_invested": months_invested,
        "core_weight": float(core_weight),
        "cost_per_dollar_traded": COST_PER_DOLLAR,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m meowth.backtest",
        description="Replay Meowth's monthly rule on the bundled price history (no network).",
    )
    parser.add_argument("--core-weight", type=float, default=0.0,
                        help="share of the pot held in the S&P 500 fund for good (0.0 to 1.0; default 0.0)")
    parser.add_argument("--output", default=REPORT_NAME, help=f"report file (default: {REPORT_NAME} in this folder)")
    args = parser.parse_args(argv)
    try:
        cfg = Config(core_weight=args.core_weight)
        cfg.validate()
        report = run_backtest(
            allowlist=cfg.allowlist, top_n=cfg.top_n, sma_months=cfg.sma_months,
            core_symbol=cfg.core_symbol, core_weight=cfg.core_weight,
        )
    except (OSError, ValueError) as exc:
        print(f"Backtest failed: {exc}", file=sys.stderr)
        return 1
    Path(args.output).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"Backtest over {report['months']} months of the bundled price history:")
    print(f"  cagr            {report['cagr'] * 100:7.2f}%   (buy-and-hold SPY: {report['benchmark_cagr'] * 100:.2f}%)")
    print(f"  max_drawdown    {report['max_drawdown'] * 100:7.2f}%")
    print(f"  sharpe          {report['sharpe']:7.2f}")
    print(f"  final_value     {report['final_value']:7.3f}   (of 1.0 invested)")
    print(f"Report written to {args.output}. Past results do not predict future results.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
