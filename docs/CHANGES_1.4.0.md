# Meowth 1.4.0 - what changed

Built 2026-11-19 in a Claude chat at the owner's request: "Build: Unattended live trading: the earlier audit's
remaining items (a hard stop for sells, a watchdog, proof that a repeated order isn't placed twice)".
Base: 1.3.2. Practice mode behaves exactly as before. Nothing here turns live trading on.

## 1. Halt everything (new)
- Stop / `!stop` / Pause only block new BUYS. The new HALT blocks everything: while the file `HALT` exists in
  the home folder Meowth sends nothing to a broker - no buy, no sell, no liquidation. Meowth never cancels
  orders, so orders already at the broker stay as they are (the texts say so).
- Set by: `!halt` (owner only, must START the message; needs no AI), `POST /api/halt`, or the red
  "Halt everything" button in the window (asks "are you sure").
- Lifted only by: `!unhalt` starting the message, `POST /api/unhalt`, or "Lift the halt" in the window (also
  confirmed). A bot or another person can never lift it. Stop, if it was on, stays on.
- Checked in the one function every order passes through (`Engine._send`): first thing, and once more
  immediately before the broker is asked. Status has `halted` and `halt_reason`; the window pill reads HALTED.
- `!halt` / `!unhalt` are deliberately not in the fleet's fixed command list (`COMMAND_WORDS_MEOWTH` is unchanged).

## 2. The first real order is checked before hands-free may apply (new, live mode only)
- Placing an order has never been tried against the real service. So in LIVE mode, until the file
  `data\live_proof.json` exists: every order needs your yes (the hands-free settings are ignored) and only ONE
  order is on its way at a time; approved orders behind it wait with status `waiting_for_check` and keep their
  approval.
- When the first real order has filled, Meowth reads Robinhood's own order list (read-only) and checks:
  the books hold the broker's order id; the broker lists that id; the broker shows no more orders for that fund,
  side and day than the books do. If all hold it writes `live_proof.json`, logs it and tells you; from then on
  your hands-free settings apply. If not, Meowth sets HALT itself and says why.
- If the list cannot be read, nothing is proven and nothing is halted; it is tried again.
- An owner-commanded liquidation is not held back by this gate (it is your own command).
- The application switches this on (`engine.supervised_live`); an Engine built on its own behaves as in 1.3.

## 3. Watchdog (new)
- In the process: the heartbeat (`health.json`) is only refreshed while the main loop keeps finishing rounds.
  After 10 minutes without one the file goes stale and one "attention" line is logged, so a hung Meowth no
  longer looks healthy to Claudia.
- Outside the process: `python -m meowth watchdog --home <home>` (or `watchdog_meowth.bat`) checks once and
  ends. Not running and not stopped on purpose -> it starts `start_meowth.bat`. It never starts a second copy.
  Running but heartbeat older than 15 minutes -> it only reports "looks stuck" (it does not kill anything).
  A polite stop (restart file, Ctrl+C) leaves `data\stopped_on_purpose`, and the watchdog then leaves Meowth
  alone. A HALT does not keep Meowth down: it is started and stays halted. Findings go to `logs\watchdog.log`.
- No scheduled task is created for you; the guide (section 13) has the one line to create it.

## 4. Never more cash than Robinhood shows (new, live mode only)
- Before a real buy Meowth reads the buying power. If Robinhood shows LESS than the books (by more than a
  cent) the buy is sized from the lower figure and one "attention" line a day says so. If it shows MORE,
  nothing changes: the books and the pot cap stand.
- Already there before 1.4.0 and unchanged: `sync_live_cash` records a difference as a deposit or withdrawal
  when nothing is open. So extra money you put in the account does reach the books later, as a deposit, and is
  still limited by the pot cap. I did not change that rule.

## 5. Robinhood's review answer is read in its real shape (fix)
- Seen on the real service (2026-11-19, read-only): `review_equity_order` answers with `order_checks` as an
  OBJECT, e.g. `{"alertType": "...", "equityNotEnoughBpAlertDetails": {...}}`, not a list. 1.3.2 read any
  object as "not a list" and would have refused every real order.
- Now: an empty list, an empty object or null = nothing to report (still subject to the checks on
  `alerts` / `warnings` / `errors`); a non-empty object = one alert, refused with
  "Robinhood's review raised an alert: <alertType>"; a non-empty list as before; any other type refused;
  a missing `order_checks` is still refused (never guessed).
- **Still unobserved:** what a CLEAN real review looks like. The agent account had no buying power, so only
  the refused form was seen. If a clean review uses a layout this code does not expect, the order is refused
  (safe), and the first supervised live order will show it.

## Tests
`tests/unit/test_v140_safety.py` (new). Changed unit tests, none of them locked: `test_v130_window.py` (two
lists gained the halt entries), `test_app_loop.py` (its live helper writes the proof file: those tests are about
an already-checked account), `test_broker.py` (`{"order_checks": None}` moved from "unclear" to clean, as
decided above). Locked acceptance and hidden tests: unchanged and passing.

## Not done / not proven
- No real order was placed; the first-order check has only run against the in-memory stand-in.
- The watchdog was not installed as a scheduled task and was not run against the live home.
- A stuck (hung) Meowth is reported by the watchdog, not restarted: killing a process mid-order is left to you.
