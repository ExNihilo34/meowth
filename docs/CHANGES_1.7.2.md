# Meowth 1.7.2 - what changed

Built in Claude chat on the owner's words of 2026-11-24: "Reopen november and prevent future closing of months",
and for the rule: "Any idle cash with a higher floor."

## What was already so
The monthly rebalance is worked on until a fresh plan is empty, nothing is open and no approval waits. The month
is then marked finished and Meowth does nothing more until the next month, unless the owner runs
`python -m meowth rebalance`. On 2026-11-24 the November rebalance finished at 07:02 PT and a deposit of 421.94 USD
arrived at 07:38 PT: it would have waited for December.

## What changed
- Inside the trading window the loop now looks at a FINISHED month and asks one rule whether to open it again
  (`Loop._auto_reopen` in `runner.py`, called from `Loop.monthly`). When the rule says yes the month is marked
  "reopened" (the same mark the owner's command writes), Meowth says so in Discord, and the normal rebalance runs
  from the pot as it is now: sells and buys, every limit, approvals as before.
- The rule is `scheduler.finished_month_reopens(idle_cash_usd, new_money_usd, min_trade_usd)`. The owner's choice:
  idle cash of 25 USD or more (`REOPEN_FLOOR_USD`), and never less than `min_trade_usd`. Where the cash came from
  does not matter.
- It never reopens: a month ended by an owner liquidation, while Stop or a halt is on, while trading is paused,
  outside the window, or in a dry run.
- It cannot loop: after a look the rule is asked again only when the cash in the books has moved by
  `min_trade_usd`. When the strategy holds cash on purpose (funds below their average), each change of that cash
  costs one reopened run that finds nothing to do and finishes again.
- `Ledger.activity_as_written` reads activity lines in the order they were written (by row number, not by their
  timestamps); `Loop._money_since_done` uses it for the deposits and withdrawals recorded after the finish. That
  figure is handed to the rule; the owner's rule does not use it.
- With `split_orders = true` a second buy of the same fund on one day gets a reference of its own, so a reopened
  month buys the same day. Without it the fund waits for the next trading day (unchanged behaviour).

## Not changed
Every limit, the rule for what to hold, approvals, the first-real-order check, the doctor check, partners.
Rollback: CURRENT back to Meowth_v1.7.1.

## Settings changed the same day (config.toml, not code)
`max_orders_per_day` 10 -> 30 on the owner's words "Increase number of max buys per day to 30". The limit counts
buys and sells together. Backup: `_backup_before_claude\reopen_v1.7.2\config.toml`.

## Tests
`tests\unit\test_v172_reopen.py` (8 tests). Full run in the code folder: 1387 passed, 1 failed
(`test_every_command_needs_a_home`, which fails the same way on 1.7.1 when the code folder sits inside the real
home folder: it finds the home's own config.toml). Held-out: 820 passed.
