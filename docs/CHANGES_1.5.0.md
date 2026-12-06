# Meowth 1.5.0 - what changed

Built 2026-11-19/20 in a Claude chat at the owner's request: "can you make the agents zapp and meowth trade with
whatever buying power happens to be available at the time? a 70/30 split, Meowth/Zapp expenditure mix, to start,
and adjustable later", with his answers "two separate accounts" and "no ceiling at all, but adjustable with a
slider". Companion release: Zapp 5.7.0.

**Off by default.** With `pot_source` absent or `"fixed"`, Meowth 1.5.0 behaves exactly like 1.4.0: all 2,040
earlier tests pass unchanged. It never applies in practice mode or in a dry run.

## 1. `meowth/fleet_allocation.py` (new; the same file, byte for byte, in Zapp)
- The owner's file `C:\AI Agent\fleet\allocation_settings.json`: shares (start: Meowth 0.70, Zapp 0.30) and an
  optional dollar ceiling per bot (start: none). Shares are held to 0..1 and scaled down together if they add up
  to more than 1.
- Each bot reports its own capital (buying power + what it holds) to `allocation_state.json`, in live mode only.
- `limit_for(agent, own capital)`: pool = own capital + the other bot's report if it is live and under 36 hours
  old; limit = share x pool, never more than the bot's own capital (the accounts are separate), never more than
  the ceiling. An unreadable settings file or an unknown capital gives no answer, and the caller keeps its fixed
  limit: nothing here can raise a limit on a guess.
- A test run or dry run can never write the real folder (pinned by a test).
- It stands on its own (it does not import fleet_budget.py) and keeps its files in the chat budget's folder.

## 2. One new setting: `pot_source = "fixed" | "buying_power"` (`meowth/config.py`)
Default `"fixed"`. An unknown value is refused when config.toml is read.

## 3. The engine (`meowth/engine.py`)
- New `apply_money_limit`, called once at the start of every rebalance, under the trade lock, after the books
  were compared with the broker. In live mode with `pot_source = "buying_power"` it reads the broker's buying
  power, adds the value of the holdings, asks `limit_for`, and uses the answer as this rebalance's `pot_cap_usd`
  everywhere the pot is enforced (planning, `risk.check_order`, status). Technically `engine.cfg` becomes a copy
  of the owner's settings carrying that pot; `engine.owner_cfg()` is the original.
- The per-order limit becomes max(the owner's `max_order_usd`, the largest single holding the rule plans for
  that pot), so a larger pot can be invested at all. It never goes below the owner's number.
- Any doubt (buying power unreadable, settings unreadable, practice, dry run): the owner's fixed pot.
- Status gains `money_limit` {source, explanation, fixed_usd, wanted_source}; a `pot` line is logged when the pot
  or its reason changes.
- Unchanged: allowlist, orders per day, approvals and hands-free, Pause, Halt, the first-real-order check, the
  cash bound, never borrowing. Note: the hands-free monthly ceiling, when its line is absent, is twice the pot,
  so it moves with the pot.

## 4. The window (`meowth/window.py`): page "Money"
Mix slider (steps of 5), a ceiling slider per bot (far right = no ceiling) with an exact-number box, Save behind
an are-you-sure dialog that states the numbers in plain words, and a table of each bot's share, ceiling, last
reported money, resulting limit and report age. It writes only `allocation_settings.json`, through one call. It
still cannot sell, and cannot touch config.toml or LIVE_OK (pinned by a test).

## 5. `meowth/app.py`
In a test or dry run the engine is given a rehearsal folder under the home's `data` folder.

## Tests
`tests/unit/test_v150_allocation.py`: 37 tests (the shared file, the setting, the engine against the stand-in
broker, the Money page including a real-widget test). Locked tests untouched. See RELEASE_MANIFEST.json for totals.

## What is NOT proven
- No real order has ever been placed by Meowth. The first-real-order check of 1.4.0 still applies.
- The share has never been worked out from real accounts; Zapp's report has never been read from a live Zapp.
- A clean (no-warning) real order review has still never been observed.
- The Money page's Save was exercised in tests with a stand-in for the dialog, not clicked by a person.
- With no ceiling, all money in the agent account is in play at the next rebalance once this is switched on.
