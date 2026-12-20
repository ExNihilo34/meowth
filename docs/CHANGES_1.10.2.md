# Meowth 1.10.2 (2026-12-11)

Built by Claude in the quality pass of 2026-12-11 (Agents project, thread "Upgrade quality of all agents and apps").

1.10.2 = 1.10.1 (the read-only `!news` command; staged on 2026-12-09) + one fix under the hood.
**How Meowth invests does not change.** Of the code in `meowth\`, only `mcp_client.py` (the Robinhood
connection) and the version line in `__init__.py` differ from 1.10.1; the build script checks that. No setting is
touched: `config.toml`, every limit, the strategy and the Event guard are as you left them.

## What changed

- **The error at a restart is gone.** The live log of 2026-12-09 holds `ERROR asyncio: Task was destroyed but it
  is pending!`. While Meowth is connected to Robinhood, the connection code waits on two small helpers ("was I
  asked to close?" and "was I asked for a fresh connection?"). When the connection dropped, those helpers were
  left waiting for ever, and one was thrown away, still waiting, when the connection was closed. Now they are
  always ended, and anything still waiting is ended before the connection's loop is closed. It was noise in the
  log, not a risk to an order: nothing is retried or replayed by this change, and order placement is still never
  repeated by the connection code.
- `tools\release_tool_1102.py` (new, read-only): checks every file of this folder against
  `docs\RELEASE_FILES_1.10.2.json`, tells whether Meowth reports a given version, and asks Meowth's own
  sign-in watcher whether the Robinhood sign-in has run out. It changes nothing and never talks to Robinhood.
  (`docs\RELEASE_MANIFEST.json` is an old list from 1.9.6 that nothing reads; it is left as it is.)
- Tests: `tests\unit\test_v1102_connection_tasks.py` and `tests\unit\test_v1102_release_tool.py` (new).

## Install

`Install_Meowth_v1.10.2.bat` in `C:\AI Agent\_staging\quality_upgrade_2026-12-11\` (type INVEST), over 1.10.0
or 1.10.1. It can also run with nobody at the PC (Tank's release lane, your decision of 2026-12-11).

1. unpacks `Meowth_v1.10.2` from `C:\AI Agent\backups\Meowth\Meowth_v1.10.2_release_2026-12-11.zip` and checks
   every file against the list it was built with
2. copies the Python environment from the running version and checks that 1.10.2 loads
3. runs `doctor`, then the read-only Robinhood check (`doctor --broker`; it places nothing). Meowth only invests
   with a version that passed this check, so **if it does not pass, nothing is switched**: the check is run again
   with the version you have, and Meowth carries on with that one. Run by Tank, the file does not even start
   the check when the Robinhood sign-in has run out (nobody is there to sign in).
4. keeps a copy of `CURRENT` and `config.toml` in `_backup_before_claude\quality_v1.10.2`, points `CURRENT` at
   1.10.2, asks the running Meowth to stop (it finishes what it is doing) and starts it again through its
   Windows task
5. waits until Meowth reports 1.10.2. If it does not within about 5 minutes, the version before is put back
   and started again, by itself.

The file ends with exit code 0 only when Meowth runs 1.10.2. It never touches the file that allows real-money
investing or the mode in `config.toml`; those stay your switches.

The way back: `Rollback_Meowth_v1.10.2.bat` (type BACK). It switches to the version that ran before, runs the
read-only Robinhood check with that version (so it may carry on as before) and restarts Meowth.

## Looked at and left alone

Meowth's live log since 2026-12-05: apart from the one error above, every warning and error belongs to the
internet outage of 2026-12-10 around 7:30 to 8:30 AM Pacific (Robinhood and Discord unreachable; Meowth
reconnected by itself). Nothing there called for a change to how Meowth invests, and none was made.
