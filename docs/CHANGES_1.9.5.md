# Meowth 1.9.5 (2026-11-28): Meowth hears Smith

Built on the owner's request of 2026-11-27/28, "add smith to #meeting_room and #break_room", and his choice of a new
patch version of each agent for the update that lets the other agents hear Smith, the fleet's security agent.

1.9.5 = 1.9.4 + the items below. 1.9.4 = 1.9.3 (Meowth's seat in #meeting_room) + the top_n range fix
(`CHANGES_1.9.3.md`, `CHANGES_1.9.4.md`). Neither was installed before, so installing 1.9.5 brings all three.
**No change to how Meowth trades**: engine, strategy, broker, risk, config.toml and every limit are as in 1.9.4.

## What changed
1. `meowth/roundtable.py` (#break_room): the shared revision 3. Smith is in `AGENTS`, so a `Smith=<bot id>` entry
   on AGENT_PEERS is kept and Meowth hears Smith's bot. "all five (of you)" joined the everyone words; `fixes`
   joined the command words (Smith's read-only `!fixes`). sha256 0f29d863509b66c7c29896a7cac1027d677e19cbadb26fb32241e94ac789269c.
2. `meowth/partners.py` (#meeting_room): the shared revision 3. Smith takes the seventh seat (`AGENTS`, `ROLES`);
   Smith does not trade and has no settings in the room. sha256 40dfc1c98c55d7d65bee0d7f4361c997a912a0cbf4c5125657fb83073fca0f5e.
3. `tools/smith_peer.py` (new): the installer uses it to add `Smith=<id>` at the end of AGENT_PEERS in .env (Smith's
   bot id from `C:\AI Agent\Smith\config.toml`, written by setup_rooms_smith.bat). Only that line changes; a zip of
   .env is written first; nothing of .env is printed. The rollback takes the entry out again.
4. `meowth/__init__.py`: the version. `home_template/CURRENT`, README: the folder name.

## Tests
2307 + 8 new pass (2315) (tests + evals/heldout, Linux, Python 3.13, DRY_RUN=1). New: `tests/unit/test_v195_smith_peer.py`,
`tests/unit/test_v195_hears_smith.py`. Changed for revision 3: `tests/unit/test_partners_shared.py` (seven seats),
`tests/unit/test_v170_partner.py` (pinned sha256), and the locked acceptance file
`tests/acceptance/test_v110_roundtable.py` (five agents, "all five", pinned sha256; relocked in docs/TEST_LOCK.json
with the reason). No other assertion changed.

## Install and undo
`_claude_install_meowth_v195.bat` (type INSTALL). It stops first, changing nothing, when Smith's bot is not set up.
Undo: `_claude_rollback_meowth_v195.bat` puts back the version that ran before (CURRENT) and takes Smith off
AGENT_PEERS.

## After installing (from 1.9.4)
The room's earlier choice of 5 picks is still stored. To go back to your 8: `!partner reset meowth` in #zapp, before
Monday 30 November, 4:00 pm Pacific (see `CHANGES_1.9.4.md`).
