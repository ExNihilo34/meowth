# Meowth 1.7.3 - what changed

Built 2026-11-24 on the owner's choice in the fleet review ("Meowth: when Robinhood's buying power can't be
read, buy nothing", answered "yes"). Base: live 1.7.2.

## The change
- In live mode with `pot_source = "buying_power"`, Meowth used to fall back to the built-in `pot_cap_usd`
  figure (300 USD by default) when Robinhood's buying power could not be read, or when the fleet's share
  could not be worked out. Now that rebalance places **no order at all** (nothing bought, nothing sold) and
  says why: "Rebalance skipped, no order placed: Robinhood's buying power could not be read ...".
  The month stays unfinished, so the next try (normally within the hour) goes ahead once the figure reads.
- Nothing is sold either on purpose: a pot of 0 would have planned to sell every holding.
- Practice mode and `pot_source = "fixed"` are unchanged.
- Same day, outside the code: the `pot_cap_usd = 300.0` line was removed from `config.toml` at the owner's
  request (it had no effect in live mode).

## Files
- `meowth\engine.py`: `apply_money_limit` returns the reason to skip; `_rebalance` stops on it.
- `tests\unit\test_v173_no_pot_no_orders.py`: new.
- `meowth\__init__.py`, `USER_GUIDE.txt`: version.

## Rollback
Write `Meowth_v1.7.2` into `C:\AI Agent\Meowth\CURRENT` and restart Meowth.
