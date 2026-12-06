# Meowth 1.9.4 (2026-11-28): the owner's own number of picks is inside Meowth's range

Found on 2026-11-28 while checking why only Zapp was talking in #meeting_room.

The owner set `top_n = 8` on 2026-11-25 ("please change to strongest 8 picks"). In the meeting room Meowth may
choose its own number of picks, and the range it was shown stopped at 5 whatever the owner had set. So the model
saw "value 8, allowed 1 to 5" and at its first turn "corrected" it:

    2026-11-26 00:00 PT  top_n 8 -> 5
    "top_n of 8 sits outside its allowed 1 to 5 range, so I set it to the maximum 5, which takes effect at
     the 1 Dec rebalance."

That was not a market judgment. It was the range. 1.9.2 and 1.9.3 both have it.

## What changed

1. `meowth/partner_side.py`: the top of the range for `top_n` is now 5 **or the owner's own `top_n` when that is
   higher** (`top_n_max`), and as before never more than the fund list holds. With the owner's 8 the range is
   1 to 8. Meowth still cannot choose more picks than the owner set once the owner is above 5.
2. Nothing else. The engine, the strategy, the other ranges, config.toml, every limit and the shared room file
   `meowth/partners.py` (revision 2, byte for byte as in Zapp 6.0.0) are as in 1.9.3. 1.9.4 includes everything
   in 1.9.3: Meowth's seat in #meeting_room (see `CHANGES_1.9.3.md`).

## What this version does NOT do

It does not put the 8 back by itself. The room's earlier choice (5) is still stored in
`C:\AI Agent\fleet\partners\overrides_Meowth.json` and is still a valid choice. The owner takes it back
in #zapp:

    !partner reset meowth

Zapp answers "Took back Meowth's changes. It now has chosen: nothing (your settings apply)."
(`!partner undo meowth` takes back only Meowth's last change; `reset` takes back all of them, so it is the one to
use here.) All three words are needed: `!partner reset` without a name resets Zapp's own choices instead, and Zapp
then trades on the owner's settings at once.

**Order.** Install 1.9.4 first, then reset. A reset while 1.9.2 or 1.9.3 is still running does take the 5 back,
but that version goes on showing Meowth "8, allowed 1 to 5", and it can choose 5 again at its next turn.

**Deadline: Monday 30 November, 4:00 pm Pacific.** Meowth fixes its own choices for a month at the first
rebalance try that falls in that month. The engine reads the month from the UTC time stamp (`meowth/engine.py`,
`_rebalance`: `month = when[:7]`), while the scheduler counts months in New York time. Normally December's first
try comes on Tuesday 1 December, 00:00 New York time (Monday 9:00 pm Pacific). But any try made after 00:00 UTC
on 1 December, which is Monday 30 November 4:00 pm Pacific, already fixes December; that happens when November's
rebalance is open that evening, for example after $25 or more arrived in the account on Monday. So the reset
is typed before Monday 4:00 pm Pacific. A reset after that counts from January, with one exception: the fixed
choices are kept in memory only, so after any restart of Meowth in December (also a restart of the PC) the next
rebalance try takes whatever is stored then, with extra sells and buys. If it is late, ask Claude before
restarting anything.

No answer from Zapp within a minute means the reset did not happen (wrong channel, or Zapp not running). The
answer "Nothing to take back for Meowth." means nothing is stored and the owner's 8 already applies.

After the reset the settings line Meowth is shown reads `top_n = 8 (1 to 8 ...)`, and the range no longer gives
the model a reason to change it. The owner sees it as "has chosen: nothing (your settings)" under `!partner`.
Meowth may still choose another number from 1 to 8 on a market judgment, as the freedom level "strategy" allows.
It says so in the agents' room (#meeting_room, or #meowth while it cannot post there), `!partner` in #zapp shows
what it has stored at any time, and `!partner reset meowth` takes it back again. So look at `!partner` once more
on Monday before 4:00 pm Pacific; if Meowth's line names a number (for example `top_n=6`) and the owner's 8 is
wanted, the reset is typed again. After the deadline `!partner` still shows what is stored, not what December
runs with. A stored number also wins over a later edit of `top_n` in config.toml until it is reset.

Going back to 1.9.2 (`_claude_rollback_meowth_v194.bat`) brings the old range, 1 to 5, back with it: 1.9.2 shows
Meowth the owner's 8 as out of range, Meowth will most likely store 5 again at its next turn, and a reset does
not hold. The go-back also restarts Meowth, so a 5 stored afterwards is used the next time Meowth trades.

One case is as it was: an owner's `top_n` larger than the number of funds on the list is still shown above the
range, because the range never exceeds the list. With 8 picks and the present list that does not arise.

## Files

    meowth/partner_side.py       top_n_max(), TOP_N_ROOM_MAX, the top_n range
    meowth/__init__.py           1.9.4
    home_template/CURRENT, README.md   the folder name
    USER_GUIDE.txt               section "NEW IN 1.9.4"
    tests/unit/test_v194_owner_top_n.py   new (22 cases)

Install: `_claude_install_meowth_v194.bat` in `C:\AI Agent\Meowth` (from 1.9.2 or 1.9.3). Going back:
`_claude_rollback_meowth_v194.bat` (to 1.9.2, the version that ran before).
