# Meowth 1.11.0 (2026-12-20): the quiet rebalance

Built by Claude as strategy iteration 1 (project "Agentic Economic Strategy", thread of 2026-12-20, the owner's
words: "rethink the designs of Meowth and Zapp and make them more efficient and effective with every iteration").

1.11.0 = 1.10.2 + one change to how a rebalance is carried out. **Which funds and companies Meowth picks does not
change**: the monthly momentum-and-trend rule, the list, every limit and the Event guard are as they were.

## The problem (from Meowth's own books)

On 2026-12-15 a deposit of 100 dollars arrived. The finished month was opened again, as it should be. Then, over
96 minutes, Meowth sent **16 orders**: it sold TXG three times, bought OKTA and sold part of it again 31 minutes
later, and so on. Every order was under 1% of the 5,935 dollar pot. The cause: every difference of 5 dollars
(`min_trade_usd`) or more between a holding and its target became an order, and the month only counted as finished
when no such difference was left. Prices move all day, so the targets kept moving a few dollars and Meowth kept
chasing them, paying the spread each time.

## The change

A new setting, `rebalance_band` (a share of the pot; the install sets **0.01 = 1%**). When a holding is off its
target by less than the band:

- a trim (sell) is **not** made
- a top-up (buy) is made only from money that is really free, largest gap first, so **new cash is still invested
  the same day**

Always carried out, as before: leaving a position for good, the first buy of a new pick, and every difference of
the band or more. If the orders that must happen lack money, the largest skipped trims are put back to pay for them.

With the books of 2026-12-15 the same deposit gives **2 buys and no sell** (MRNA 58.29 and OKTA 41.76 dollars), and
the month is finished a minute later.

Code: `meowth\drift.py` (new, a pure function), `meowth\engine.py` (`plan_rebalance` hands its orders to it when the
band is above 0), `meowth\config.py` (the setting, 0.0 to 0.25, default 0.0 = exactly the 1.10.2 behaviour).

## Tested against the version before

`C:\AI Agent\_iterations\2026-12-20_iter01\meowth\eval_band.py`, the bundled 23 years of monthly prices (10 base
funds, top 3), champion = 1.10.2 (band 0):

| band | return per year (cost 0.05%) | return per year (cost 0.3%) | worst drop | orders per month |
|---|---:|---:|---:|---:|
| 0 (1.10.2) | 11.55% | 9.85% | -17.0% | 3.6 |
| 0.5% | 11.57% | 9.87% | -17.0% | 3.0 |
| **1% (installed)** | **11.58%** | **9.89%** | -17.1% | **2.5** |
| 2% | 11.57% | 9.89% | -17.1% | 2.3 |
| 4% | 11.64% | 9.96% | -17.1% | 2.2 |

Read honestly: on the monthly rule the band costs nothing and saves about 30% of the orders; the return is the same
within noise (the gain of 0.03 points a year is not a result). It holds in both halves of the history. The real
saving is inside a day, when a month is opened again for new money: that cannot be measured on monthly prices, and
is shown by the replay of 2026-12-15 above (16 orders -> 2). The monthly test does not cover the long stock list
(no price history for it on this PC).

## Tests

`tests\unit\test_v1110_quiet_rebalance.py` (new, 17 tests: the rule, the 2026-12-15 case, the setting, the engine
with and without a band), `tests\unit\test_v1110_release_tool.py` (from 1.10.2's, plus the `band` step).

## Install and the way back

`Install_Meowth_v1.11.0.bat` in `C:\AI Agent\_staging\strategy_iteration_01_2026-12-20\` (type INVEST), over
1.10.0, 1.10.1 or 1.10.2. Same steps as 1.10.2's installer (file check, Python environment, doctor, the read-only
Robinhood check, backup of `CURRENT` and `config.toml`, switch, restart through the Windows task, wait for the new
version to report, put the old one back if it does not), plus one: it adds `rebalance_band = 0.01` to `config.toml`.

`Rollback_Meowth_v1.11.0.bat` (type BACK) puts `CURRENT` and `config.toml` back. An older Meowth refuses to start
with a setting it does not know, so the rollback always restores `config.toml` as well.

To switch the band off without a rollback: set `rebalance_band = 0.0` in `config.toml` and restart Meowth.
