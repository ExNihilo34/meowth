"""2.2.0: the ranking in words must be the rule itself, never a second opinion."""

from __future__ import annotations

import random

import pytest

from meowth import ranking
from meowth.strategy import CASH, momentum_trend_targets, wide_targets

DAY1 = "2026-01-05T15:00:00+00:00"


def market(rng, count):
    out = {}
    for n in range(count):
        length = rng.choice([1, 2, 5, 12, 13, 14, 20])
        price, closes = rng.uniform(5, 500), []
        for _month in range(length):
            price *= rng.choice([1.0, rng.uniform(0.8, 1.25)])
            closes.append(price)
        out[f"S{n:02d}"] = closes
    if rng.random() < 0.2:
        out["BAD"] = [1.0] * 12 + [float("nan")]
    if rng.random() < 0.3 and count > 1:
        out["S01"] = list(out["S00"])  # a tie
    return out


def same(told, rule):
    assert set(told["weights"]) == set(rule)
    for symbol, weight in rule.items():
        assert told["weights"][symbol] == pytest.approx(weight, abs=1e-12)
    for row in told["rows"]:
        assert row["weight"] == pytest.approx(rule.get(row["symbol"], 0.0), abs=1e-12)
        assert (row["outcome"] == "held") == (row["symbol"] in rule) and row["why"]


def test_weights_equal_the_plain_rule():
    rng = random.Random(1)
    for _ in range(1500):
        closes, top = market(rng, rng.randint(0, 12)), rng.randint(1, 60)
        months, young = rng.randint(2, 12), tuple(s for s in closes if rng.random() < 0.3)
        same(ranking.explain(closes, top, months, young), momentum_trend_targets(closes, top, months, short_ok=young))


def test_weights_equal_the_wide_rule_with_caps_and_families():
    rng = random.Random(2)
    names = ("leveraged", "inverse", "crypto", "stocks")
    for _ in range(3000):
        closes, top = market(rng, rng.randint(0, 25)), rng.randint(1, 60)
        months, young = rng.randint(2, 12), tuple(s for s in closes if rng.random() < 0.3)
        wide = {
            "groups": {s: rng.sample(names, rng.randint(1, 2)) for s in closes if rng.random() < 0.6},
            "group_caps": {n: rng.choice([0.0, 0.01, 0.1, 0.25, 0.5, 1.0]) for n in names},
            "symbol_caps": {"stocks": rng.choice([0.0, 0.03, 0.1, 1.0])},
            "families": {s: rng.choice("abc") for s in closes if rng.random() < 0.3},
        }
        same(ranking.explain(closes, top, months, young, wide), wide_targets(closes, top, months, short_ok=young, **wide))


def up(rate, months=14):
    return [100 * (1 + rate) ** m for m in range(months)]


def test_the_reasons_say_what_happened():
    fading = [*up(0.2, 13), 420.0]  # strong over a year, below its average now
    closes = {"BIG": up(0.09), "TWIN": up(0.08), "FADE": fading, "COIN": up(0.07), "LEV": up(0.065), "STK": up(0.06), "OK": up(0.05), "LAST": up(0.01),
              "NEW": [5.0]}
    wide = {"groups": {"COIN": ["crypto"], "LEV": ["leveraged"], "STK": ["stocks"], "BIG": ["crypto"]},
            "group_caps": {"crypto": 0.25, "leveraged": 0.0, "stocks": 0.5}, "symbol_caps": {"stocks": 0.1},
            "families": {"BIG": "b", "TWIN": "b"}}
    told = ranking.explain(closes, 4, 10, wide=wide)
    why = {r["symbol"]: r["why"] for r in told["rows"]}
    assert why["BIG"] == "picked: 25.0% of the pot"
    assert why["TWIN"] == "same bet as BIG, which ranks higher"
    assert "below its 10-month average" in why["FADE"] and "25.0% stays in cash" in why["FADE"]
    assert why["COIN"] == "your limit of 25% for crypto funds is used up"
    assert why["LEV"] == "your settings allow no leveraged funds"
    assert why["STK"] == "picked: 10.0% of the pot, less than a full place because of a limit"
    assert why["OK"] == "picked: 25.0% of the pot"
    assert told["unranked"] == ["NEW"] and told["weights"][CASH] == pytest.approx(0.25)
    assert why["LAST"].startswith("picked: 15.0%")


def test_the_plan_of_the_running_program_carries_the_ranking(live_world):
    world = live_world(winners=("GLD", "QQQ", "SPY", "IWM"), families=(("SPY", "IWM"),))
    plan = world.engine.preview_plan(DAY1)
    rows = plan["ranking"]["rows"]
    held = {r["symbol"]: round(r["weight"], 4) for r in rows if r["outcome"] == "held"}
    assert held == {s: w for s, w in plan["targets"].items() if s != CASH} and held
    assert "same bet as SPY" in {r["symbol"]: r for r in rows}["IWM"]["why"]


def test_a_failing_explanation_never_costs_the_plan(live_world, monkeypatch):
    world = live_world()
    monkeypatch.setattr(ranking, "explain", lambda *a, **k: 1 / 0)
    plan = world.engine.preview_plan(DAY1)
    assert plan["ok"] and plan["orders"] and plan["ranking"] is None
