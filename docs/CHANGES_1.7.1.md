# Meowth 1.7.1 - what changed

Built in Claude chat on the owner's words of 2026-11-21: "please ensure that buying power is checked and up to
date at all times".

## What was already so
In live mode Meowth read the broker's buying power when a rebalance began (for the pot), again before every buy
(a buy is sized from the lower of the books and the broker), and every five minutes to bring the books in line.

## What changed
- The broker's buying power is now read once a minute in live mode (`Loop.live_upkeep`,
  `Engine.watch_buying_power`; a read-only call). Every read anywhere in Meowth is remembered with its time
  (`Engine.buying_power_seen`).
- When that figure differs from the books, the books are brought in line at once (at most every two minutes)
  instead of at the next five-minute sync. As before, nothing is recorded while an order is open or anything is
  unclear.
- The desk Meowth shows Zapp now carries `buying_power_usd` and `buying_power_read_seconds_ago`. A read older
  than three minutes is shown as unknown, never as current.
- Fix: with `pot_source = "buying_power"` the desk showed the fallback `pot_cap_usd` (300) as "Jacob's pot", and
  Meowth told Zapp it was capped at $300. It now shows the pot the next rebalance would really start from: the
  buying power plus what Meowth holds (`pot_usd_now`, `pot_is`). The working-pot setting's upper bound follows it.

## Not changed
Every limit, the rule, approvals, the doctor check. `meowth/partners.py` is unchanged (same file as Zapp 5.11.1).

## Checks
`python -m pytest tests --import-mode=importlib` with TRIUMVIRATE_SANDBOX=1: 1376 passed, 4 skipped (1369 from
1.7.0 + 7 in `tests/unit/test_v171_buying_power.py`). `evals/heldout`: 820 passed.

## Install
Double-click `C:\AI Agent\Meowth\_claude_install_meowth_v171.bat`. Rollback: `Meowth_v1.7.0` back into CURRENT and
run restart_meowth.bat.
