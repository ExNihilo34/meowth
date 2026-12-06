# Meowth 1.3.0 - what changed

Built 2026-11-19 in a Claude chat at the owner's request: "finalize the build of Meowth, with a UI window of
professional quality, reminiscent of the one made for Zapp ... as hands-free as possible ... comprehensive
debugging, resource efficiency, and code cogency ... capping total conversational expenditure to $2/day in
API token usage across the fleet." Includes everything in 1.1.1 (low effort for Sonnet 5.5) and 1.2.0
(shorter follow-up replies).

Shipped settings behave as before: practice mode, every order asks first. Nothing in this version turns live
trading on or approves an order by itself; those switches stay the owner's.

## 1. Desktop window (new)
- `python -m meowth window --home <home>` or double-click `open_window.bat` in the home folder.
- Native window (tkinter, nothing extra to install): black, neon orange, cyan. Pages: Overview (total value,
  five number tiles, hands-free meter, chart against the whole market), Holdings, Approvals (Approve / Deny),
  Activity, Fleet chat (the shared chat budget).
- It is a client of the local dashboard API on 127.0.0.1 with this session's access key. It holds no trading
  logic, cannot sell, and cannot change a setting. Approving a real-money order asks "are you sure" first.
- Refreshes every 2 s (10 s when minimised); the chart's points once a minute; a part of the window is redrawn
  only when what it shows has changed. Closing the window does not stop Meowth.
- Files: `meowth/window.py`, `home_template/open_window.bat`, `tests/unit/test_v130_window.py` (20 tests).

## 2. Hands-free ceiling (new, off until the owner turns the dial)
- `approval_threshold_usd` (existing dial, shipped at 0 = ask about everything) still decides which orders may
  go out without asking. New: `hands_free_month_cap_usd`, a ceiling on the dollars that may go out without
  asking in one calendar month. Default: twice the pot. Past it, Meowth asks again. Approved orders do not
  count against it. Either dial at 0 means "always ask".
- Files: `meowth/risk.py` (`may_skip_approval`, `hands_free_month_cap`), `meowth/engine.py`
  (`hands_free_usd`), `meowth/config.py`, `meowth/app.py` (status block `hands_free`).

## 3. Shared fleet chat budget (new)
- `meowth/fleet_budget.py` (the same file in every agent): all bots together may spend at most $2.00 a day on
  chat; at most 75% of that on bot-to-bot talk. One small file in `C:\AI Agent\fleet`, written under a lock.
  A damaged or unreachable file means no chat (fail closed). A settings file can lower the cap, never raise it.
- Typed commands (`!stop`, `!status` ...) need no model and are never blocked.
- Files: `meowth/fleet_budget.py`, `meowth/llm.py` (`FleetMeter`), `meowth/fleet.py`, `meowth/runner.py`.

## 4. Fixes from the 2026-11-19 audit
- `!resume` only acts when it starts the message (a quoted or mid-sentence "!resume" no longer re-allows buying).
- A buy that filled at Robinhood but could not be written to the books stays open and is flagged, instead of
  being closed as if nothing happened.
- A quote is used only while that fund's own price is fresh (one fresh fund no longer vouches for the others).
- `requirements.txt` now lists `discord.py` and `mcp`, so a new version's setup installs the Discord and
  Robinhood connectors by itself.
- The one test that was skipped on Windows (time zone of "good until") now runs everywhere.

## Checks
See `docs/RELEASE_MANIFEST.json` for the final counts. Locked acceptance and hidden tests are unchanged.
`meowth/roundtable.py` is byte-identical to the fleet's revision 2.

## Not in this version
Unattended live trading is still not released: it needs a first supervised live run (ref_id de-duplication and
order ids proven against the real service), a hard stop for sells, and a watchdog. See USER_GUIDE.txt section 7.
