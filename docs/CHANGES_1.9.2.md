# Meowth 1.9.2 (2026-11-25): a young fund is judged on the history it has

Asked for by the owner on 2026-11-25: "if a fund is not known how to be judged based on limited price history,
please use whatever price history is available to judge the fund instead of selling immediately".
1.9.1 (never installed) left a fund with under 13 months of prices out of the ranking, which meant: sold if held.

## What changed (only for funds named in `optional_funds`; every other symbol is treated exactly as before)

1. History (`app.HistorySource`): a young fund comes into the month's table with the unbroken run of month-end
   closes that ends last month, when that run has at least 2 closes.
2. Score (`strategy.momentum_score`): the mean of the 1, 3, 6 and 12-month returns THAT EXIST. 2-3 closes: the
   1-month return. 4-6 closes: 1 and 3 months. 7-12 closes: 1, 3 and 6 months. 13 closes: unchanged.
3. Trend test: last close above the mean of the closes it has (up to sma_months), as for any other symbol.
4. Too new to judge (under 2 month-end closes): not bought. If held (moved in by the owner) it is LEFT AS IT IS,
   not sold and not added to, and its value is kept out of the money the rule hands out (`engine.plan_rebalance`).
   It is judged from the first rebalance at which it has 2 closes.
5. Caps and families apply to a young fund as to any other.

## What it means in practice

Judged does not mean kept. The rule still holds only its strongest picks (8 from this install on, the owner's words "please change to strongest 8 picks"; top_n in config.toml) out of the whole list, so a young fund
stays only if it ranks there and is above its own average; otherwise it is sold at the rebalance like any other.
A short history is a weaker signal than a long one (one good month can put a new fund on top), and none of this
could be backtested, because young funds have no past to test on.

State of the five young funds on 2026-11-25 (month-end closes through October 2026): PBPH 12, NVPS 5, NGIF 5,
KCHP 2, ACHP 1 (ACHP is held as it is until the December 1 rebalance gives it a second close).

Tests: tests/unit/test_v192_young_funds.py (8). Whole suite: 1439 passed, 1 failed (the same Discord settings test
that fails on 1.7.3 in the build environment), 4 skipped; held-out 820 passed.
