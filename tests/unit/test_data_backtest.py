import json
import math

import pytest

from meowth import backtest
from meowth.config import DEFAULT_ALLOWLIST
from meowth.data import PriceBook, PriceError, read_monthly_csv
from meowth.strategy import momentum_trend_targets


def test_bundled_history_has_every_fund():
    book = PriceBook()
    assert set(DEFAULT_ALLOWLIST) | {"SHY"} <= set(book.symbols())
    closes = book.month_end_closes(DEFAULT_ALLOWLIST)
    assert all(len(series) >= 13 and all(math.isfinite(x) and x > 0 for x in series) for series in closes.values())
    assert len(closes["GLD"]) < len(closes["SPY"])  # leading blanks are dropped, not turned into values
    assert book.quote("SPY") == closes["SPY"][-1]
    assert sum(momentum_trend_targets(closes).values()) == pytest.approx(1.0)
    with pytest.raises(PriceError):
        book.quote("NOPE")


def test_quotes_cache_is_used_only_when_newer_than_the_history(tmp_path):
    (tmp_path / "data").mkdir()
    book = PriceBook(tmp_path)
    last_close = book.month_end_closes(["SPY"])["SPY"][-1]
    book.save_quotes({"SPY": 811.5, "BAD": -1}, ts="2099-01-01T00:00:00+00:00")
    assert PriceBook(tmp_path).quote("SPY") == 811.5 and PriceBook(tmp_path).quote("QQQ") == book.month_end_closes(["QQQ"])["QQQ"][-1]
    book.save_quotes({"SPY": 5.0}, ts="2000-01-01T00:00:00+00:00")  # older than the history: not used
    assert PriceBook(tmp_path).quote("SPY") == last_close
    assert not list((tmp_path / "data").glob("*.csv"))  # the bundled history is never extended


def test_backtest_meets_the_contract_targets(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert backtest.main([]) == 0
    report = json.loads((tmp_path / "backtest_report.json").read_text(encoding="utf-8"))
    for key in ("cagr", "max_drawdown", "sharpe", "benchmark_cagr", "months", "final_value"):
        assert isinstance(report[key], (int, float)) and not isinstance(report[key], bool)
    assert all(isinstance(value, (int, float)) for value in report.values())
    assert report["cagr"] >= 0.05 and report["max_drawdown"] >= -0.35 and report["sharpe"] >= 0.4
    assert report["max_drawdown"] < 0 and report["months"] > 200
    assert report["final_value"] == pytest.approx((1 + report["cagr"]) ** (report["months"] / 12))
    assert report["core_weight"] == 0.0


def test_backtest_core_weight_flag(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    plain = backtest.run_backtest()
    full = backtest.run_backtest(core_weight=1.0)
    assert full["cagr"] == pytest.approx(full["benchmark_cagr"], abs=0.002)  # all SPY, less one tiny entry cost
    assert backtest.run_backtest(core_weight=0.0) == plain
    assert backtest.main(["--core-weight", "0.5", "--output", "half.json"]) == 0
    assert json.loads((tmp_path / "half.json").read_text(encoding="utf-8"))["core_weight"] == 0.5
    assert backtest.main(["--core-weight", "1.5"]) == 1


def test_backtest_uses_only_past_closes(tmp_path):
    dates, columns = read_monthly_csv(backtest.BUNDLED_CSV)
    path = tmp_path / "prices.csv"
    symbols = list(columns)
    rows = ["date," + ",".join(symbols)]
    for i, day in enumerate(dates):
        cells = []
        for symbol in symbols:
            value = columns[symbol][i]
            if value is not None and i == len(dates) - 1 and symbol not in ("SPY", "SHY"):
                value = value * 3  # a wild last month must not change earlier decisions
            cells.append("" if value is None else repr(value))
        rows.append(day + "," + ",".join(cells))
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    base = backtest.run_backtest()
    changed = backtest.run_backtest(csv_path=path)
    assert changed["months"] == base["months"] and changed["benchmark_cagr"] == pytest.approx(base["benchmark_cagr"])
    assert changed["final_value"] >= base["final_value"]  # only the held funds' last return can differ
