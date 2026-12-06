# Meowth 1.9.8 (2026-12-06)

Asked for by the owner on 2026-12-06, after NIO, LCID, VOO, VTI, ASML and BND were moved into Meowth's account and
buying stopped (NEEDS_ATTENTION) because they were not on the list in config.toml: "please ensure that this does not
occur again in the future".

1.9.8 = 1.9.7 (the 24-hour Robinhood sign-in reminder, built 2026-12-02 and never installed) + automatic adoption of
any holding moved into the account.

## What changed
- `engine._adopt_transfers`: with `adopt_transfers = true`, extra shares of ANY symbol are taken into the books
  (before: only symbols on the allow-list). As in 1.9.1 this needs: Robinhood shows MORE shares than the books, no
  order is open, and a usable price. It is booked as a deposit of the value followed by a buy, so cash is unchanged.
- New `meowth/adopted.py` and the file `data/adopted_symbols.json`. Every adopted symbol that is NOT on the list is
  written there. When Meowth starts, those symbols are added to the allow-list and to `optional_funds` in memory
  (config.toml is never changed). They are then judged under the 1.9.2 young-fund rule: with 2 or more month-end
  closes they are ranked, kept or sold like anything else; with fewer they are held as they are and kept out of the pot.
- Between adoption and the next start, an off-list holding has no month-end prices loaded yet: it is held as it is
  (not sold, not added to) and kept out of the pot.
- Extra shares with no usable price are tried again at every check. They do not raise NEEDS_ATTENTION for 3 days
  (`adopted.GRACE_DAYS`). If there is still no price after that, they are raised as before.
- Unchanged safety checks: fewer shares than the books, unconfirmed orders and stuck orders still raise NEEDS_ATTENTION
  at once. With `adopt_transfers = false` everything behaves as in 1.9.6.

## Downsides to know
- An adopted holding is the rule's to keep or sell. At the next monthly rebalance (or on "Rebalance now"), anything that
  is not among the month's picks is sold. On the owner's list this includes companies under `min_stock_price` (NIO and
  LCID on 2026-12-06).
- Off-list symbols are judged as funds: the company caps (`max_weight_per_stock`, `max_stocks_weight`) and the $5 price
  floor do not apply to them. To give one of them the company rules, add it to `allowlist` and `stocks` in config.toml.
- Rolling back to 1.9.6/1.9.7 after an off-list adoption leaves those shares in the books but off the list.
  1.9.6 never buys a symbol that is off the list, but its rebalance does SELL any held symbol that has no target. It
  would sell those shares at its next rebalance. To keep them, add them to config.toml before rolling back.

## Tests
- New `tests/unit/test_v198_auto_adopt.py` (8 checks): an off-list transfer is adopted and remembered; it is held as
  it is until it can be judged; it joins the allow-list as a young fund from the next start; fewer shares still raise
  attention; no price = retried without attention; no price after the grace days = raised; adopt_transfers off = old
  behaviour; a damaged file is read as empty.
- `test_v191_adopted_transfers.py::test_a_symbol_off_the_list_is_never_adopted` was removed. It checked the opposite
  of what the owner asked for.
- Full suite: `pytest tests` 1519 passed and 2 failed. The 2 failures also happen on 1.9.7 on this PC: the old Discord
  false alarm, and a check that finds the live config.toml beside the code folder. `pytest evals`: 820 passed.

## What did not change
The strategy, the limits, config.toml and the order code. Nothing here places, changes or cancels an order.
Rollback: `_claude_rollback_meowth_v198.bat`.
