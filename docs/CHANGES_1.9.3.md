# Meowth 1.9.3 (2026-11-25): the agents' meeting room

Asked for by the owner on 2026-11-25: "creating a new channel, #meeting_room for inter-agent deliberations. please
add all agents." and "in #meeting_room agents will be able to give advice and recommendations on improvements,
make plans with memory, and form relationships. From here, they can make proposals and improvements to themselves".

Nothing about how Meowth trades changed: the engine, the strategy, config.toml and every limit are as in 1.9.2.

## What changed

1. `meowth/partners.py` is revision 2, the same file byte for byte as in Zapp 6.0.0 and Morpheus 1.2.0. The talk
   Meowth had with Zapp is now a room of six seats (Zapp, Meowth, Morpheus, NineS, Key, Claudia). An agent that
   has not been given its seat yet is simply "not there". New in the room:
   - **advice**: one agent can give another a concrete recommendation. It is words: the one advised decides.
   - **plans**: the room keeps up to 8 open plans, each with its next step; anyone may move a plan on or close it.
   - **memory**: each agent keeps up to 24 short notes of its own, and one note about each partner (what they
     are good at, where they were right or wrong). They are shown to it again at its next turn.
   - **round the table**: answers go in the room's order, 90 seconds apart, so each hears the ones before it.
   - **lost answers**: a model answer that is empty or cut off is said in the log and tried again after 15, 30,
     60 ... minutes (at most 3 hours). It no longer counts as "answered" and no longer uses up the day's turns.
   What an agent may change is what it could change before: its OWN settings, inside the ranges and the freedom
   level the owner gave (`!partner off|propose|strategy|limits` in #zapp). Code is never changed by an agent; ideas
   for code are written up as proposals for the owner.
2. The room's talk is posted in the Discord channel **#meeting_room** by Meowth's own bot
   (`DiscordAdapter.room_notify`). The channel's id is read from the shared switches file
   (`C:\AI Agent\fleet\partners\settings.json`, key `meeting_channel_id`); Zapp finds the channel by its name and
   writes it there, so nothing has to be set up for Meowth. Until the channel is known, or when Discord refuses
   the post, the line is posted in #meowth as before, and the log says so once.
   Notices for the owner (a setting Meowth changed, a proposal it wrote) still go to #meowth, with a one-line
   copy in the room.
3. `partner_side.ANSWER_TOKENS` 1400 -> 2200: the answer may now also carry advice, a plan and notes.

## What the owner has to do

- The Meowth bot must be allowed to see and post in #meeting_room (View Channel, Send Messages).
- Zapp 6.0.0 finds the channel. Until Zapp 6.0.0 runs, `!partner room <channel id>` is not available and
  Meowth keeps posting its side of the talk in #meowth.

## Files

    meowth/partners.py           revision 2 (shared; sha256 pinned in tests/unit/test_v170_partner.py)
    meowth/partner_side.py       the room callback, ANSWER_TOKENS, wording
    meowth/discord_adapter.py    room_notify(), room_text(), the room outbox in post_once()
    meowth/runner.py             hands room_notify to partner_side.build
    meowth/__init__.py           1.9.3
    home_template/CURRENT, README.md   the folder name

Tests: tests/unit/test_partners_shared.py (34, the same file as in Zapp), tests/unit/test_v170_partner.py (+4),
tests/unit/test_v193_meeting_room.py (3). Rollback: `_claude_rollback_meowth_v193.bat` (CURRENT back to
Meowth_v1.9.2; config.toml is not touched by this version). The files the room keeps (plans.json, memory_*.json,
advice.jsonl) are ignored by 1.9.2.
