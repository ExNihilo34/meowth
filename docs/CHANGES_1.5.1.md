# Meowth 1.5.1 - what changed

Built 2026-11-20 in a Claude chat on the owner's words: "if meowth's and zapp's buying power are divided by separate
accounts, then the 70/30 split is redundant. give zapp access to all buying power in the individual account and meowth
all buying power in the MCP account." Companion release: Zapp 5.7.2. Base: live 1.5.0.

## In one sentence
With `pot_source = "buying_power"` (already in your config.toml), Meowth's pot is now ALL the money really in Meowth's
own Robinhood agent account, no longer 70% of a pool. The mix still exists, but only if you choose it on the Money page.

## What changed
- `meowth/fleet_allocation.py`, revision 2 (byte-identical to Zapp 5.7.2's copy): the settings file gains `"basis"`:
  `"own_account"` (the default, also for a missing file or one saved by 1.5.0) or `"shared_pool"` (1.5.0's rule,
  unchanged). own_account: limit = this agent's own capital (buying power plus the value of what it holds), then your
  ceiling if you set one; the shares and the other bot's report are not used. An unknown basis or an unreadable file
  gives no answer, so `pot_cap_usd` stays in force. `write_settings`, `read_settings` and `view` carry the basis.
- `meowth/window.py`, Money page: a two-way choice at the top, "Each bot uses all of its own account" (default) /
  "Split one pool by a mix"; the mix slider is greyed out and cannot be moved unless the split is chosen; the table's
  Share column reads "all"; Save's are-you-sure text says which of the two you chose. It still writes only
  `C:\AI Agent\fleet\allocation_settings.json`.
- Words only (no logic): `meowth/engine.py` (comments, docstring of `apply_money_limit`), `meowth/config.py`
  (comments, the text of the sample config), README, USER_GUIDE section 15. The status line now reads, for example,
  "$1,100.00: all of this account's own money".
- `meowth/__init__.py`, `home_template/CURRENT`: version. Tests: `tests/unit/test_v151_own_account.py` (new);
  `tests/unit/test_v150_allocation.py` now chooses the mix explicitly and pins the new file hash.

## What did not change
`apply_money_limit` itself (one call to `fleet_allocation.limit_for`, as in 1.5.0), when the pot is worked out (once,
at the start of a rebalance), the per-order rule, the ten funds, orders per day, approvals, hands-free, Pause, Halt,
the first-real-order check, practice mode (always `pot_cap_usd`), and everything with `pot_source = "fixed"`.
Locked tests are byte-identical. `roundtable.py` and `fleet_budget.py` are byte-identical.

## What this means for your account today
Meowth is live with `pot_source = "buying_power"` and no ceiling. Under 1.5.0 the pot at the next rebalance would be
the smaller of 70% of both accounts together and Meowth's own account. Under 1.5.1 it is simply Meowth's own account,
all of it. Set a ceiling on the Money page if you want less. The first real order still waits for your Approve.

## Not proven
- Stand-in broker only. Meowth has never placed a real order; the pot has never been worked out from the real account.
- The Money page was built and saved in tests and looked at on screen; Save was not clicked against the real folder.
- The hands-free monthly ceiling, when its line is left out, is twice the pot, so it grows with the account.
