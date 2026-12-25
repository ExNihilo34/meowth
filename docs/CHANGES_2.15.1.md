# Meowth 2.15.1: smaller fixes from a fourth independent review

**How Meowth trades did not change.** The rule, the list, every limit and `config.toml` are as in 2.15.0.

## Fixed

- Shares that were moved in and still wait for a price: when their file could not be written at that moment, the check
  of the books failed, and the rebalance with it. Now they wait for the next check.
- The hour of quiet for such a file starts again after an open order, and for shares that are moved in anew.
- A deleted `data/adopted_symbols.json` is written again at the next check, not only after two restarts.
- A request that Meowth sees much too late, such as after the PC slept, is also answered with "nothing was done".
- Report for Claude hides more ways to write an account number, a key or an amount, and keeps error numbers readable.
- The installer says what to do when it cannot put the old version back.
