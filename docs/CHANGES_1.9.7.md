# Meowth 1.9.7 (2026-12-02)

Asked for by the owner on 2026-12-02: "Have meowth give me reminders to re perform a live login 24 hours in advance."

## Why
Robinhood's sign-in for Meowth lasts about a week (`expires_in` = 593855 s in the token answer) and was not
renewed by itself. The sign-in saved on 25 Nov 15:37 (PC time) ran out on 2 Dec 12:35. Meowth kept running but
could not trade, and the only sign was a browser page that Meowth opened every 20 minutes.

## What changed
- New `meowth/login_watch.py`. Once a minute it reads (never logs or sends) `data/mcp_auth.json` to work out the
  expiry: the file's last-change time + `expires_in`.
  - 24 hours before: one Discord message and a dashboard notice.
  - After it has run out, while Robinhood is not connected: one Discord message saying a sign-in is needed now.
  - What was sent is kept in `data/login_reminder.json`, so a restart does not repeat it. A new sign-in starts over.
- `runner.py`: the step "sign-in reminder" runs in every tick, after "connection upkeep". If it can't be set up,
  trading goes on without it.
- Home folder: `sign_in_again_meowth.bat` backs up `mcp_auth.json` to `_backup_before_claude\sign_in_backups`,
  removes only the old tokens, and restarts Meowth so the Robinhood sign-in page opens now.
- Tests: `tests/unit/test_v197_login_reminder.py` (9 checks). The full suite passes: 1512 passed. Two checks
  depend on where this PC keeps the code and on its live settings, and fail on 1.9.6 too.

## What did not change
Trading, the fund list, `config.toml` and every limit. Nothing here places, changes or cancels an order.
Rollback: `_claude_rollback_meowth_v197.bat`.
