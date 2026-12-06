# Meowth 1.9.6 (2026-12-01): price history is asked fresh when the trading window opens

Built on the owner's request of 2026-12-01, "Write an update first so that this does not happen again".
1.9.6 = 1.9.5 + the fix below. **No change to how Meowth trades**: engine, strategy, broker, risk, config.toml
and every limit are as in 1.9.5.

## What went wrong on 2026-12-01
Meowth works on an unfinished month in Robinhood's overnight session too (`extended_hours = true`). At 00:00
New York time on Tue 1 Dec it read Robinhood's monthly price history; November's bar was not posted yet, so it
answered "no rebalance: Robinhood's price history for SPY is not complete (November 2026 is missing)". The
history may be asked at most 12 times a UTC day, 10 minutes apart. The overnight retries used all 12, and
from then on the kept answer was repeated without asking Robinhood again until 00:00 UTC (4 pm Pacific), after
the trading window had closed. Robinhood had November's bar by the morning; Meowth did not look.

## What changed
1. `meowth/app.py`, `HistorySource._may_ask`: the 12 tries a UTC day are counted apart for inside the trading
   window (10:00-15:30 New York, `scheduler.in_rebalance_window`) and outside it. Tries made overnight or after
   hours can never use up the window's tries.
2. Same place: the first look after the window opens asks at once (the 10-minute wait is skipped that once)
   and forgets the "incomplete" answer kept from before the window, so the dashboard stops showing the night's
   warning. If the fresh answer still has the gap, the warning comes back.
3. `HistorySource._from_broker`: when the newest month is the one missing, one plain log line a month:
   "Robinhood has not posted <Month>'s prices yet; Meowth will ask again, and asks fresh when the trading
   window opens". A hole further back (a real data problem) is not described this way.
4. `meowth/__init__.py`: the version. `home_template/CURRENT`, README: the folder name.

Unchanged: 12 tries per count and 10 minutes between tries otherwise, the PriceError path (no rebalance at all
on an incomplete history), the month's price-source pin, the bundled-file fallback.

## Tests
New: `tests/unit/test_v196_history_window.py` (6 tests: overnight tries never use up the window; the first look
in the window does not wait and the gap holds again afterwards; 12 + 12 at most; a failed window read does not
keep the night's warning; the log line once a month; an older hole is not called "not posted yet").
Results of the full runs are in `docs/VERIFICATION.md` at the end.

## Install and undo
`C:\AI Agent\Meowth\_claude_install_meowth_v196.bat` (type INVEST). It copies 1.9.5's Python environment,
runs the read-only Robinhood check (`doctor --broker`), switches CURRENT to Meowth_v1.9.6 and restarts Meowth
through its Windows task. Restarting also clears the stuck state of 2026-12-01, so the December rebalance can run
inside the window. Undo: `_claude_rollback_meowth_v196.bat` (type BACK) puts Meowth_v1.9.5 back.
