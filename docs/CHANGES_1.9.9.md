# Meowth 1.9.9 (2026-12-06)

Asked for by the owner on 2026-12-06: "please make it show the plan in an update."
Before 1.9.9, 'Plan the rebalance (dry run)' in Fleet Apps ran a separate process with no Robinhood connection. In live
mode it could only answer "this month's signal prices come from Robinhood and cannot be read right now".

1.9.9 = 1.9.8 + a plan preview that comes from the running Meowth.

## What changed
- `python -m meowth rebalance --dry-run` (the Fleet Apps 'Plan' button): when Meowth is running, the request goes to
  the running Meowth, the same way 'Rebalance now' does, as the new command `plan`. The running Meowth answers with its
  real plan: the pot, this month's targets, each SELL and BUY with dollars (now and target), and the reason for it.
  Reasons: this month's pick; trimmed to target; company under the $5 price floor or without 13 months of prices;
  same bet as a family member that ranks higher; not among the top picks or below its 10-month average. An order that
  would wait for your Approve is marked. Notes say if buys would be held back (NEEDS_ATTENTION) or Meowth is halted.
  When Meowth is not running, the old offline dry run is used, with a hint to start Meowth.
- `engine.preview_plan`: computes the pot and the plan exactly as `rebalance()` does (the same `plan_rebalance`), but
  it never calls an order method. It does not compare or adopt the books, and it does not freeze a new month's own
  settings. The settings it touches are put back afterwards.
- `runner.carry_out("plan")` and the request loop accept `plan`. A plan request does not make the loop look at the
  month again.
- Price-history budget: `HistorySource.may_read_for_plan`. Robinhood's history may be asked at most 12 times a day for
  each half of the day. A plan is refused while 6 or fewer of those requests are left (`PLAN_KEEP_TRIES`), so pressing
  Plan can never use up what a real rebalance needs. Once the month's prices are loaded, a plan asks Robinhood for
  nothing.

## Settings
`config.toml` is not changed by the install. It keeps the settings made on 2026-12-06: Jake's 12-05 transfers on the
list, and VOO and VTI grouped with SPY (settings v1.9.8.1).

## Tests
- New `tests/unit/test_v199_plan_preview.py` (12 checks): a preview never reaches an order method; it shows the same
  symbols and sides a real rebalance then carries out; every order has a reason (top picks, price floor, family
  duplicate); the engine is left as it was; halt is shown; the running loop answers and refuses a plan; the history
  budget is kept; the plan prints sells before buys with dollars and reasons.
- `pytest tests`: 1531 passed and 2 failed. Both failures also happen on 1.9.7 and 1.9.8 on this PC: the old Discord
  false alarm, and a check that finds the live config.toml beside the code folder. `pytest evals`: 820 passed.

## What did not change
The strategy, the limits, config.toml and every order path. Rollback: `_claude_rollback_meowth_v199.bat` (back to 1.9.8).
