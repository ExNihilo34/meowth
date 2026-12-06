# Meowth 1.6.0 - what changed

Built 2026-11-21 in a Claude chat on the owner's words: "please ensure that ... meowth is able to trade on overnight
or after-hours markets as well as during market days", then "build it anyway (Meowth 1.6.0), knowing it could only
trade whole shares of EEM and TLT at night and everything else would wait for 9:30. then get meowth live".
Base: 1.5.1.

## In one sentence
With `extended_hours = true` in config.toml (live mode only), Meowth also works on an unfinished monthly rebalance in
Robinhood's pre-market, after-hours and overnight sessions, with whole-share limit orders for the funds Robinhood
trades then; everything else waits for regular hours.

## What changed
- `meowth/config.py`: new setting `extended_hours` (true/false, default false), also in the sample config.
- `meowth/scheduler.py`: `session(now)` ('regular', 'pre', 'after', 'overnight', 'closed') and
  `off_hours_session(now)` ('extended_hours', 'all_day_hours' or None). Narrow on purpose: no after-hours on an
  early-close day; overnight only from 20:00 on a trading day or Sunday into a trading day.
- `meowth/broker.py`: `submit(..., market_hours=, limit_price=)` places a whole-share limit order, good for the day,
  tagged for that session (anything else is refused before the broker is asked); `quote_books` (bid, ask, newest
  last trade) and `off_hours_tradable` (get_equity_tradability, already on the allow-list). A regular order is
  what it was.
- `meowth/engine.py`: `_off_hours_plan` turns each planned order into whole shares at the ask (buy) or bid (sell),
  or lets it wait: fund not tradable now, no bid/ask, bid and ask more than 0.5% apart, price more than 5% from the
  last one, less than one share, below min_trade_usd, or Robinhood could not be asked. `_send` lets such an order
  through the market-hours gate only while that same session lasts. At night no new approval is requested
  (`_night_approval` uses a yes already given for at least that amount, else the order waits). Liquidations are
  unchanged (regular hours only).
- `meowth/runner.py`: the monthly loop and the `rebalance` command also run in those sessions when the setting is
  on; a night in which everything waits is a quiet try (looked at again every 30 minutes).
- `meowth/app.py`: live mode tells the engine which session it is.
- Version, `home_template/CURRENT`, README, USER_GUIDE section 16. New tests: `tests/unit/test_v160_extended_hours.py`.

## What did not change
Regular-hours trading, the monthly rule, the ten funds, every limit (per-order cap, pot, orders per day, hands-free
ceiling), approvals by day, Stop, Halt, the first-real-order check, practice mode, chat, the window. Locked tests are
byte-identical.

## Checks
- `python -m pytest tests`: 1321 passed, 4 skipped (41 new) in the build sandbox; one test
  (`test_from_settings_reads_the_agents_channel`) needs TRIUMVIRATE_SANDBOX set and fails the same way on 1.5.1 there.
- `python -m pytest evals/heldout`: 820 passed.

## Not proven
- Stand-in broker only. Meowth has never placed a real order, by day or by night. The first real order still waits
  for the owner's Approve, and is asked in regular hours.
- Whether Robinhood accepts an 'all_day_hours' order on every weeknight (holiday eves are skipped on purpose).
  Robinhood's own review runs before every order; an order it objects to is not placed.

## Known limit worth a look (not new)
With the pot now the whole account (about 1,200 USD) and `core_weight = 0.5`, the index core wants about 600 USD of
SPY, but `max_order_usd = 200.0`: that buy is refused by the per-order cap until the owner raises it.
