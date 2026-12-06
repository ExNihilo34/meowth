# Meowth 1.6.1 - what changed

Built 2026-11-21 in a Claude chat on the owner's words: "can you make $250 the max order limit, but allow zapp to
place as many consecutive orders as it would like to of a given asset?" (asked which bot: "Both"; asked about
approvals: "No approval needed"). Base: 1.6.0, which was written to the PC but never started.

## In one sentence
With `split_orders = true` a buy larger than `max_order_usd` is bought in pieces of at most `max_order_usd`, one after
the other (the next once the one before has filled, also several on one day), instead of being refused.

## What changed
- `meowth/config.py`: new setting `split_orders` (true/false, default false), in the sample config too;
  `unreachable_settings` no longer warns about targets above the cap when it is on.
- `meowth/engine.py`: `_piece_ref` (today's order for a fund and side; once it has FILLED the next piece gets its own
  reference '#2', '#3', ...); a buy above the cap is clipped to one piece in `_rebalance`; at night a whole-share
  order is also at most one piece; `apply_money_limit` keeps the owner's `max_order_usd` when split_orders is on
  (before, with the whole account as the pot, it raised the per-order limit to the largest planned holding).
- Version, `home_template/CURRENT`, README name, USER_GUIDE section 17. New tests: `tests/unit/test_v161_split_orders.py`.

## Settings written to config.toml with this release
`max_order_usd = 250.0`, `approval_threshold_usd = 250.01` (was 250.0, so that a 250 USD piece needs no approval, as
the owner chose), `split_orders = true`, `extended_hours = true`.

## What did not change
With split_orders = false: everything, including 1.6.0's behaviour. Sells (never capped), the monthly rule, the pot,
max_orders_per_day, the hands-free month ceiling, Stop, Halt, the first-real-order check. Locked tests are byte-identical.

## Correction
The 1.6.0 notes said the 600 USD index-core buy would be refused by `max_order_usd = 200`. That was wrong for this
home: with `pot_source = "buying_power"` Meowth already raised the per-order limit to fit it.

## Not proven
Stand-in broker only. Meowth has never placed a real order.
