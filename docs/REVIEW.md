# Review record: Meowth v1.0.0 (Stages 2, 3 and 5)

Reviewer seat: an independent Claude subagent in its own context. It never wrote or edited code; it wrote findings
only, and reproduced most of them with its own probe scripts. The Orchestrator decided each finding; the Builder
fixed; the Reviewer re-checked every fix and the whole diff each time.

## Final verdict (Reviewer, final review round 2)
**Practice mode: release YES. Supervised live shake-down: allowed YES. Unattended live: NO.**
The one condition for the shake-down: the Robinhood agent account holds no more than the pot cap.

## Summary of the four rounds
| Round | Found | Outcome |
|---|---|---|
| Stage 2, round 1 | 5 blockers, 11 majors, 8 minors (F1-F24) plus O1 from the Orchestrator; almost all in the live path | All accepted; decisions D1-D11 |
| Stage 3 verification, round 2 | 20 of 25 resolved; 1 new blocker (G1: a re-sent buy skipped the STOP file), 6 majors, 6 minors (G1-G13) | All accepted; decisions E1-E12 |
| Stage 5 final review, round 1 | G1-G13 all resolved; 1 major (K1: owner `settle` command), 2 minors (K3, K4); K2 is a question for the first live run | K1, K3, K4 fixed |
| Stage 5 final review, round 2 | K1, K3, K4 resolved; no blocker or major left | Release |

## Known minor issues shipped in 1.0.0 (accepted by the Orchestrator)
- L1: a summary for a period that contains only the undo of an owner settlement reads oddly ("-1 fills").
- L2: the `orders` command can say "still checking" for an order the running Meowth has already flagged; the
  dashboard and the NEEDS_ATTENTION file are right.
- L3: the plausibility check for a hand-entered sell uses the last price Meowth knows, which can be old without a
  connection; the preview shows the comparison and `--force` overrides.
- K2 (open question, not a defect): if approval in the Robinhood app is on and Robinhood's answer carries no order
  id, each order must be settled by hand. The first supervised live run answers this.

The full reports and decisions follow, in order.



---

<!-- Stage 2: review round 1: REVIEW_round1.md -->

# Meowth 1.0.0: independent review, round 1 (Stage 2, findings only)

Reviewer seat. No source, test or document file was changed; the only file written is this report. Throwaway probe scripts are in `/tmp/probe` (outside the project). The visible suites pass (488 passed: 217 unit + 271 acceptance). Nothing under `heldout` was touched, no `.env` was read, no connector or network was used. Two side effects inside the project, neither a source change: the prescribed test run rewrote `backtest_report.json` in the project root (an acceptance test runs the backtest there; same numbers), and importing the package from my probes refreshed the bytecode files in `meowth/__pycache__`.

## Verdict

**Not ready for real money.** The pure parts are sound: strategy, config, ledger arithmetic, `risk.check_order`, approvals store, dashboard request handling, heartbeat, backtest. Practice mode with the paper broker behaves as the contract says. The problems are almost all in the live path, which every test avoids by using an instantly-filling paper broker. With a broker whose orders are not filled in the same call, I reproduced: the pot cap exceeded 2x; an uncertain order re-sent the next day under a new ref without a successful reconcile; real orders declared "not found" and their fills never recorded (the dashboard then shows $0 equity while the account holds $300 of funds, and the buys are booked as a "withdrawal"); one real fill recorded twice; a replacement buy that is never placed after the sell; a review step that passes anything it does not understand; and `liquidate --yes` selling the practice book and printing "filled" on a live home. There are 5 blockers, 11 majors. Practice mode can ship after the non-live majors; live mode needs the blockers fixed and a real read-only shake-down of the connector first.

## Requirements

| Id | Status | Evidence |
|---|---|---|
| R1 | satisfied | Tests + my probes: ties by name, strict SMA, top_n > universe, bad args raise. |
| R2 | satisfied | 12 closes, NaN, zero, bool closes all ignored; `{'CASH': 1.0}`. |
| R3 | satisfied | Read `config.py`; tests cover zero caps, NaN, unknown keys. |
| R4 | satisfied | Idempotent by external_id; different amount raises; survives reopen. |
| R5 | satisfied | Hand-checked buy/buy/sell/dividend/withdrawal to the cent (cash 870.11, basis 105.35, realized 24.35). |
| R6 | satisfied | Oversell and overbuy raise ValueError; dry-run rows change nothing. |
| R7 | satisfied | Tests; read `summary()` and `activity()`. |
| R8 | satisfied | Read `risk.py` fully; every rule present, STOP blocks buys only. |
| R9 | satisfied | Tests; read `PaperBroker.submit`. |
| R10 | cannot tell | Passes with the test fake's review shape. Fails open on shapes it does not recognise (F5). |
| R11 | satisfied as worded | Per ref_id it holds. Across days the engine side-steps it with a new ref (F1). |
| R12 | satisfied | `external_actions_blocked()` checked first in `submit`. |
| R13 | satisfied | Tests; atomic `consume`. Approved approvals never expire (F7). |
| R14 | satisfied | Tests; read `plan_rebalance`. |
| R15 | satisfied as worded | Same day, same ref: blocked. See F1, F2, F7 for the gaps around it. |
| R16 | satisfied | No buy path bypasses `check_order`; liquidate sells with STOP. |
| R17 | satisfied | Tests; dry-run writes `dry_run` rows only. |
| R18 | satisfied | Keys present. `mode` reads "practice" on a live book when the account check fails (F8). |
| R19 | satisfied | Tests + my hostile-request probe (401/403 paths, no GET changes state). |
| R20 | satisfied | Tests. |
| R21 | satisfied | Wrong, reused, 121-second-old codes all 409, nothing sold. |
| R22 | satisfied | No config endpoint exists (POST /api/config, /mode, /caps ... all 404). |
| R23 | satisfied | Tests; heartbeat thread every 30 s; second copy exits 3. |
| R24 | satisfied | Tests. `liquidate --yes` has a separate defect (F4). |
| R25 | satisfied by inspection | All listed elements in `index.html`/`app.js`, no external URL, all text via `textContent`. Not rendered in a browser. Two misleading texts: F8c, F10. |
| R26 | satisfied by inspection | Owner-id check before approve/deny; disabled without token. Never connected to Discord (F19). |
| R27 | satisfied at start-up | All three conditions enforced in `build_runtime` and again in `_order_broker`. |
| R28 | satisfied | Only `ensure_config` writes config (create-if-missing); proposals are files only. |
| R29 | cannot tell | Operational. |
| R30 | satisfied | Tests + probes. Large core weights collide with `max_order_usd` (F16). |
| R-SAFE-1 | satisfied, one caveat | Nothing hard-coded, tokens not logged. `open` prints the dashboard token to the console (F21). |
| R-SAFE-2 | **not satisfied** | Unbounded call rate to `get_equity_historicals` (F13); no reconnect after a lost session (F8a). |
| R-SAFE-4 | satisfied | Daily order count enforced; counts open order refs too. |
| R-SAFE-5 | **not satisfied (live)** | Pot cap exceeded 2x in reproduction (F1). |
| R-SAFE-6 | satisfied | STOP refuses every buy, including already-approved ones. |
| R-SAFE-7 | **not satisfied** | F1 (uncertain order re-sent next day), F2 (acknowledged order treated as absent), F14. |
| R-BT-1 | satisfied | Ran it in a scratch folder: cagr 0.1155, max_drawdown -0.170, sharpe 0.84, 273 months. |

## Findings

"Reproduced" means I ran code and saw it. "Reading" means from the source only.

### Blockers

**F1. Open live orders are invisible to the pot cap and to the duplicate guard; a later UTC day buys everything again.** Blocker. Reproduced.
- Where: `engine.py` 149-156, 302-324, 371-493; `broker.py` 68-70 (the ref is derived from the date).
- What: cash and invested value passed to `check_order` come only from recorded fills. An order that is `submitted` or `uncertain` reserves nothing. The duplicate guard is the per-day ref, so on another UTC day (which starts at 7 or 8 pm New York time) the same buy gets a new ref and passes every check.
- Reproduction (`/tmp/probe/probe_a.py`, fake broker that leaves orders `queued`, `approval_threshold_usd` above the order size): day 1 places GLD/QQQ/SPY $100 each, day 2 places all three again. `total dollars sent to the broker: 600.0 pot cap: 300.0`. With the default threshold 0 the engine simply asks for the same three approvals again, with no hint that identical orders are open, and sends them when approved (`total dollars sent: 600.0 open orders in ledger: 6`). With `place_equity_order` raising on day 1 and the order list unreadable, day 1 correctly refuses to resend, day 2 sends the same three buys under new ref_ids while the day-1 refs are still `uncertain`.
- How it happens for real: `python -m meowth rebalance` has no market-hours check (F15), so orders placed in the evening queue overnight; Robinhood's own in-app approval can hold an order overnight (the README mentions it); or a fill that cannot be parsed stays `submitted` for ever.
- Today the only backstop is the broker refusing for lack of buying power when the account holds exactly the pot cap. That is the broker's limit, not Meowth's.
- Fix must achieve: open orders (submitted, uncertain, sending) count against cash, pot cap and the per-symbol duplicate check regardless of date; no new order for a symbol and side while an earlier one is unresolved.

**F2. Reconcile turns an order the broker has acknowledged into "not found"; its fill is then never recorded.** Blocker. Reproduced.
- Where: `broker.py` 492-524 (date filter at 506-507), 459-464; `engine.py` 33 (`_RESEND_OK`), 607-639.
- What (a): `reconcile()` sends `created_at_gte` = the date of the *latest* event for that ref, and every reconcile of an open order writes a new `submitted` event stamped now. After the first reconcile past UTC midnight the filter is today's date, the order created yesterday is excluded, and the ref becomes `not_found`.
- What (b): any order list that does not show the order (empty page, other field names) has the same effect, even when the broker returned an order id at placement.
- Reproduction (a) (`probe_b2.py`, one consistent simulated clock): `23:59 reconcile: submitted x3`, `00:00 (+1 day): submitted x3`, `00:01 (+1 day): not_found x3`, last query `{'created_at_gte': '2026-11-03'}` while the broker still holds three `queued` orders created 2026-11-02. The broker then fills them; Meowth records nothing; the next cash sync books `-300.0` as a withdrawal; `status equity: 0.0` while the account holds about $300 of funds.
- Reproduction (b) (`probe_n.py`): after `not_found`, a second run the same day places all three again with the same ref_ids. Protection then rests entirely on Robinhood de-duplicating by ref_id, which nobody has verified.
- Consequences: real positions Meowth cannot see, rebalance or liquidate; a ledger that says the money was withdrawn; 21 `order_events` rows after four reconciles (one row per open order per minute, for ever).
- Fix must achieve: an order the broker acknowledged is never downgraded to "does not exist" by a failed lookup; the lookup window is anchored to when the order was first sent; the ledger is checked against the broker's positions (`broker_positions()` exists at `broker.py` 617 and is never called) and a mismatch stops trading and tells the owner.

**F3. The fallback match in reconcile credits one real order to two refs.** Blocker (ledger shows positions that do not exist). Reproduced.
- Where: `broker.py` 536-560.
- What: when no order carries the ref_id, any agent order for the same symbol and side created later is accepted as "ours".
- Reproduction (`probe_o.py`, account with $600): day 1 three uncertain attempts that never reached the broker; day 2 three real orders. Reconcile reports six fills. `broker really holds 1 share of each. Ledger says: {'GLD': 2.0, 'QQQ': 2.0, 'SPY': 2.0}`, `fills in ledger: 6`, `status invested: 600.0`.
- Fix must achieve: one broker order can settle at most one ref; a guess is never recorded as a fill.

**F4. `liquidate --yes` on a live home sells the practice book and reports "filled" when the broker connection cannot be opened.** Blocker. Reproduced.
- Where: `__main__.py` 182-210 (no mode check or mode message on the `--yes` path), `app.py` 295-336.
- Reproduction (`/tmp/probe/home_e`, config `mode = "live"`, `LIVE_OK`, a live ledger holding SPY, an old practice ledger holding DBC/EFA/SPY, no connection possible): `liquidate` prints `Would sell (live mode): SPY 0.500000 shares`. `liquidate --yes` prints `sell DBC $100.00 filled / sell EFA $100.00 filled / sell SPY $100.00 filled`, exit 0. The live position is untouched; the practice positions are gone.
- Why it matters: this is the emergency exit. The owner is told the sale happened.
- Fix must achieve: a live home never falls back to the practice book for a trading command; if live selling is impossible the command says so, sells nothing and exits non-zero.

**F5. The order review fails open: an answer it does not understand counts as "no problems".** Blocker for live (places when unsure). Reproduced.
- Where: `broker.py` 219-263; `mcp_client.py` 249-268 (turns plain text into `{"text": ...}` and an empty result into `{}`, so the "not an object" guard can never fire with the real client).
- Reproduction (`probe_d.py`): `{}`, `{"text": "Order cannot be placed: insufficient buying power."}`, `{"messages": [...]}`, `{"can_submit": False, "reason": "Account restricted"}`, `{"eligible": False}` all give `problems: []`, and end to end the order goes on to `place_equity_order` (`submitted`). In the other direction a clean `{"order_checks": [{"name": "buying_power", "passed": True}]}` is treated as a problem, so live could also never trade.
- Fix must achieve: the review passes only on a positively recognised "clean" answer whose shape has been confirmed against the real service; anything else places nothing.

### Major

**F6. Live mode: when a fund is replaced, the sell goes out and the replacement buy is never placed.** Reproduced.
- Where: `engine.py` 424-447 (risk check runs before the sell has filled), `runner.py` 158-169 (follow-up only fires on a newly approved approval).
- Reproduction (`probe_c.py`): December swaps GLD for IWM. Activity: `Order refused: buy IWM for $100.00. pot cap: invested 300.00 + notional 100.00 would exceed 300.00` (twice). Sell GLD is approved, sent, filled, reconciled; two weeks of ticks later `cash 100.00 positions ['QQQ', 'SPY']`. IWM is never asked for. In practice mode (`probe_c2.py`) it works only because paper fills are instant, and it takes two approval rounds plus a "refused" line each month.
- Fix must achieve: buys that depend on sell proceeds are carried out once the sells settle, without a second trigger from the owner; no alarming "refused" entry for a normal rotation.

**F7. An approval authorises any later order for the same fund and side, of any size, and never expires once approved.** Reproduced.
- Where: `engine.py` 256-278, 450-459; `approvals.py` 70-73.
- Reproduction (`probe_g.py`): G1: owner approves `sell SPY 12.0`; the targets change; the engine sells the whole position, `('SPY', 'sell', 112.0, 'filled')`. Only buys are capped at the approved amount. G2: three buys approved, Stop pressed, 25 days later Resume: all three are placed at the new prices on the old approvals (`approval status 25 days later: {'approved'}`).
- Fix must achieve: an approval covers one specific order (fund, side, amount within a small tolerance, day or short validity) and nothing else.

**F8. Live runtime after a lost connection or one failed account check.** Reproduced (b, c, d); reading (a).
- (a) `mcp_client.py` 209-224, 276-299: no reconnect. Once the session ends every call raises until a manual restart. A process that must work a month after it started will meet this.
- (b) `engine.py` 116-126, 551-585; `app.js` 119-128: when `get_accounts` fails, `status()["mode"]` becomes `practice`, so the page shows the badge PRACTICE and "Pretend money." above the real positions. Probe: `status mode: practice | positions still shown: ['GLD', 'QQQ', 'SPY']`.
- (c) `engine.py` 540-544; `app.js` 205-214: liquidation is refused (`Liquidation not sent: live trading is not allowed`) but the endpoint answers 200 and the page says "Liquidate sent for every position" because it only tests for dry-run. The same false message appears for any refused or failed sell.
- (d) `runner.py` 148-156: the "rebalance started" marker is written before `engine.rebalance()`. One failed account check at 10:00 gives `Rebalance skipped, no order placed` and the month is spent: `10 minutes later, connection fine again -> monthly ran: False`.
- Fix must achieve: reconnect with bounded back-off; the page never calls real money pretend; a failed liquidation is reported as failed; a rebalance that placed nothing for a transient reason is retried inside the window; the owner gets a notice.

**F9. A missed window skips the whole month silently.** Reproduced (`rebalance_due` on day 2 is False); design gap.
- Where: `scheduler.py` 110-121, `runner.py` 129-156.
- The window is 10:00-15:30 New York, which is 7:00-12:30 where the owner lives (Seattle; this location comes from the user's memory profile, not from the project). If the PC is asleep or off for that half day, or the approvals are not answered within 24 hours, or Stop is on, nothing happens until next month, and nothing says so. The README never mentions sleep.
- Fix must achieve: at least a clear notice (dashboard, activity, Discord) that this month's rebalance did not happen and why; the contract owner should decide on catch-up.

**F10. Default practice mode never sees a new price, and is described as "real prices".** Reproduced.
- Where: `app.py` 299, 318-321; `data.py` 193-204; README line 5 and 84-88; `app.js` 125 ("Pretend money at real prices").
- Reproduction (`probe_m.py`, simulated clock to mid-2028): every month the same targets (DBC, SPY, EFA from the 2026-10-30 row), `equity 300.0 income 0.0` for ever, no staleness warning. Real quotes need the full Robinhood connection plus `MEOWTH_BROKER_QUOTES=1`.
- Why it matters: the README tells the owner to go live "after practice mode has run the way you expect". A flat line proves nothing, and practice also hides F6.
- Fix must achieve: say plainly on the page and in the README when prices are the frozen bundled ones, and warn when the history is older than last month.

**F11. Without `--home`, Meowth uses the parent of its own folder as home.** Reproduced.
- Where: `app.py` 35-37.
- Reproduction: code in `/tmp/probe/agents/AI Agent/Meowth/meowth`, run `python -m meowth status` from the Meowth folder: `home: /tmp/probe/agents/AI Agent`, and `config.toml`, `data/`, `logs/`, `proposals/` are created there. That folder's `.env` would be read too. On the owner's PC the parent is the folder shared with the other agents (the `C:\AI Agent\...` layout is from the user's memory notes), which breaks "read and write only inside its home folder" and could collide with other agents' `STOP`, `health.json` or `.env`. The .bat files always pass `--home`; a hand-typed command does not.
- Fix must achieve: no default that points outside Meowth's own folder (require `--home`, or default to the folder that holds the package).

**F12. Start-up failures are invisible to a layperson.** Reproduced.
- Where: `start_meowth.bat` (no `pause` on failure), `runner.py` 276-363, `__main__.py` 408-412.
- Reproduction: a bad line in `config.toml` (I appended `pot_cap_usd = 300,0` in a scratch home), then `run`: prints `error: Cannot overwrite a value (at line 34, column 18)`, exit 1. The message does not name the file, nothing is written to `logs\meowth.log` beyond "starting", and a double-clicked window closes at once. Same for a taken port or a damaged ledger (`error: file is not a database`).
- Fix must achieve: the window stays open on failure, the message names the file and what to do, and the error is in the log.

**F13. While the monthly run waits for price history it calls the broker every tick.** Reproduced. R-SAFE-2.
- Where: `runner.py` 129-147 (`force=True`), 183-197.
- Reproduction (`probe_p.py`): 242 `get_equity_historicals` calls in 10 simulated minutes, about 8,000 over one window, if the month-end bar is not found (an unverified response shape makes that likely).
- Fix must achieve: a bounded retry schedule for this call.

**F14. Liquidate is not idempotent in live mode.** Reproduced.
- Where: `engine.py` 506-547 (fresh `uuid4` ref at 531; open sells are not considered).
- Reproduction (`probe_k.py`): two liquidations before the first sell fills send two sells for the full quantity. Only the broker stops an oversell.
- Fix must achieve: no second sell for shares already covered by an open sell.

**F15. The trading commands run beside the running process with no lock, no market-hours check and no reconcile.** Reading; consequences shown in F1 and F2.
- Where: `__main__.py` 127-165, 201-210; `scheduler.market_is_open` (104-107) is never called.
- `rebalance` (which the README recommends "if you do not want to wait") and `liquidate --yes` open their own broker session while `run` is active, can place market orders at any hour (they queue overnight), and exit without reconciling. The engine's trade lock is per process.
- Fix must achieve: one trading process at a time per home, and real orders only while the market is open, or an explicit refusal.

**F16. A target above `max_order_usd` is refused whole, every month; the automatic proposal steers toward that.** Reproduced.
- Where: `engine.py` 167-202, `risk.py` 65-68, `proposals.py` 139-172.
- Reproduction (`probe_q.py`, default caps): `core_weight 0.5 -> SPY 200 refused, invested 100`; `0.75 -> invested 50`; `1.0 -> invested 0`; `top_n 1 -> invested 0`. The proposal rule suggests +0.25 steps of `core_weight` and the README suggests trying 0.5.
- Fix must achieve: either the plan respects the per-order cap (several orders across days, still inside every limit) or config validation and the proposal refuse combinations that can never be carried out.

### Minor

- **F17.** `runner.py` 208-227: if the quote fails at the first tick of a UTC day the snapshot for that day is never retried (reproduced: `quote calls: 1`, no point for the day).
- **F18.** `engine.py` 607-639 (assumption 36): every difference between buying power and ledger cash becomes a deposit or withdrawal. It hides the errors in F2 and F3, treats unsettled proceeds and any margin or instant-deposit buying power as cash movements, and logs "matched" even when `record_deposit` returned False (seen once: two syncs in the same second with the same amount share an id). Dividends count as deposits, so live "lifetime income" understates R5's definition (disclosed in the README).
- **F19.** `discord_adapter.py` 154-168: after five failed starts (about 7.5 minutes of no internet) phone approvals are off until restart; only a log line says so. Reading.
- **F20.** Fail-open details in the live reader, reading: `agentic_allowed` accepts a single account record that carries no number (`broker.py` 583-586); `buying_power_usd` takes the first matching field anywhere in the response (608-615); month labels come from `begins_at[:7]` with no time-zone handling (628-651). `doctor --broker` checks none of the order, quote or history shapes.
- **F21.** `__main__.py` 223-224: `open` prints the address with the dashboard token to the console (R-SAFE-1 says no secret in output; it is short-lived and local). `data/mcp_auth.json` holds the Robinhood OAuth tokens in plain text and `chmod` does nothing on Windows. `MEOWTH_LOG_LEVEL=DEBUG` also switches on third-party debug logging, whose content I could not check (neither `mcp` nor `discord.py` is installed here).
- **F22.** `restart_meowth.bat`: gives up after about 30 seconds, deletes the SHUTDOWN request, and the old process keeps running with the old settings (the two messages do say so). Reading.
- **F23.** Assumption 35: months after October 2026 are appended as unadjusted closes to a dividend-adjusted history, so live signals drift from the backtested rule (bond and property funds score lower). Reading.
- **F24.** Small items, reading: `Engine(paper_fallback=True)` is the default and is what the R27 tests exercise, while the application relies on passing False; CLI commands and the running process share one rotating log file (rotation fails on Windows while both hold it); 2028-07-03 is a first trading day with a 13:00 close but the window runs to 15:30; `dollar_amount` can be sent as "0.00" when `min_trade_usd` is 0 (`broker.py` 399).

### Builder assumptions worth a decision

- **36 (cash sync):** risky as built, see F18 and F2. It makes the ledger agree with the broker by inventing cash movements.
- **Live/practice separation:** sound inside `run` (separate files, `paper_fallback=False`, live files created only after the gate). Broken at the command line (F4).
- **15 (2% trim):** sound. It only ever shrinks a buy and `check_order` still runs afterwards.
- **40 (automatic proposal):** files only, never applied. One-directional, and it proposes settings the caps then refuse (F16).
- **17 and 24:** approvals matched per fund and side (F7); reconcile guessing (F3).
- **31:** first trading day only, no catch-up (F9).

### Tests that are too weak to mean much

- Every engine test uses a broker that fills instantly. Nothing covers `submitted`, partially filled, overnight or unreadable orders with the engine, the run loop in live mode, `sync_live_cash`, or `reconcile_open`. F1, F2, F3, F6 and F14 all live there.
- R10 and R11 are checked against the test's own invented response shapes. They say nothing about the real service.
- R15 and R-SAFE-5 are only checked within one day and one process.
- R27 checks the gate at construction with the default `paper_fallback=True`; no test covers the CLI paths on a live home (F4) or a gate that fails mid-run (F8).
- No test checks what an approval is bound to (F7), a missed window (F9), or the .bat files, `mcp_client.py` and `discord_adapter.py` (not run at all).

## Checked and found sound

- Strategy and blend functions against the contract text, including ties, short and bad series, argument errors, and that the argument is not modified.
- Ledger: exact micro-dollar arithmetic, average cost, realized P&L, idempotency, append-only triggers (UPDATE and DELETE abort even through the raw connection), behaviour on a damaged file (clear error, `doctor` reports it).
- `risk.check_order`: every rule, NaN and infinity handling, STOP blocks buys including already-approved ones.
- Approval store: decide once, expiry of pending requests, atomic consume across processes.
- Dashboard: bound to 127.0.0.1 only; bearer token with constant-time compare; token not in the page, the static files or the request log; Host and Origin checks; no path traversal out of the static allow-list (11 attempts, all 404); no GET changes state; no config endpoint; two-step liquidation code single-use, tied to its fund, 120 seconds by the strictest clock; strict CSP; all server text inserted with `textContent`.
- Live gate at start-up: all three conditions, re-checked before orders; a failed check never unlocks live.
- Order placement is never retried inside `mcp_client`; the "uncertain" marker is written before the call, so a crash mid-call still reads as uncertain.
- Single-instance lock (OS lock, released on crash, `msvcrt` on Windows and `fcntl` elsewhere, each imported only where it exists); heartbeat written atomically from its own thread.
- .bat files: CRLF, quoted paths, always pass `--home`, no shell-specific syntax.
- No hard-coded secrets; `.env` read only from the home folder (subject to F11); `DRY_RUN` and the sandbox flag can only be switched on by `.env`, never off.
- R28: nothing edits config, allow-list, caps or code at run time.
- No deprecated standard-library calls that I could find for Python 3.15 (`datetime.utcnow`, `asyncio.get_event_loop` are absent). Not verified: whether `mcp` and `discord.py` install on 3.15.
- Wording: no promise of profit, no character imagery or show references, the name appears as plain text only.
- The `.env` file in the project root was not read; the check runner creates a comment-only one there when none exists.


---

<!-- Orchestrator decisions on round 1: STAGE3_DISPOSITIONS.md -->

# Stage 3: orchestrator dispositions on REVIEW_round1.md

Read `docs/REVIEW_round1.md` first. Every finding F1-F24 is ACCEPTED unless stated otherwise below. Where the
reviewer left a choice, the decision is here. The contract (docs/CONTRACT.md) and the locked tests in
`tests/acceptance/` do not change: you may now READ `tests/acceptance/` (never edit it), never read `heldout/`.
All existing tests must stay green. Do not change any documented public signature or default.

## Facts about the real Robinhood Trading MCP tools (from their published tool descriptions and two real
## read-only calls made by the orchestrator on 2026-11-10; treat these as the confirmed shapes)

- Every successful tool answer is an object `{"data": {...}, "guide": "..."}`. Real samples are saved in
  `tests/fixtures/robinhood_quotes_sample.json` and `tests/fixtures/robinhood_historicals_sample.json`.
  Use them in unit tests of the parsers.
- `get_equity_quotes(symbols)`: `data.results[]`, each `{quote: {symbol, last_trade_price, venue_last_trade_time,
  last_non_reg_trade_price, previous_close, bid_price, ask_price, has_traded, state, ...}, close: {symbol, date,
  price, interpolated, source}}`. Prices are decimal strings. Surface `has_traded == false` or `state != "active"`
  as "no usable quote". Above 20 symbols `closes` is omitted.
- `get_equity_historicals(symbols<=10, start_time, end_time, interval="month", adjustment_type)`:
  `data.results[]`, each `{symbol, interval, bounds, bars: [{begins_at: "2026-10-01T00:00:00Z", open_price,
  close_price, high_price, low_price, volume, session, interpolated?}]}`. Bars are left-edge labelled in UTC, so
  the bar that begins 2026-10-01 is October and its close_price (755.72 for SPY) equals the bundled 2026-10-30
  close. Only COMPLETED bars are returned; `end_time` is rounded down to the start of its interval. Default
  adjustment is 'split' ('all' is intraday only), so monthly bars are split-adjusted but NOT dividend-adjusted.
  Ignore bars with `interpolated == true`.
- `review_equity_order(account_number, symbol, side, type, dollar_amount|quantity, market_hours, time_in_force)`:
  "Returns the current quote plus pre-trade alerts (buying power, PDT, instrument halt, etc.)". The alert list is
  `order_checks`; the answer also carries `customer_approval_required` (true means: a later place call does NOT
  place the order, it goes to the customer to approve or decline in the Robinhood app). Requires an
  `agentic_allowed=true` account. Exact nesting of these two fields inside `data` is NOT confirmed.
- `place_equity_order(... same parameters ..., ref_id)`: "pass a fresh UUID as ref_id on the first call for each
  logical order, and re-send the SAME ref_id on retries of transient transport failures". IMPORTANT: "The order is
  placed under its approval id, so the ref_id on the placed order differs from this value". So an order CANNOT be
  found in the order list by our ref_id. The only reliable handle is the order id returned by the place call.
  Market and dollar/fractional orders are regular-hours only; "placed after hours as regular_hours they queue for
  the next regular open".
- `get_equity_orders(account_number, order_id?, state?, symbol?, created_at_gte?, agent_initiated?, cursor?)`:
  `orders[]` newest first (inside `data`); single-order mode by `order_id` returns at most one entry. States: new,
  queued, confirmed, unconfirmed, partially_filled, filled, cancelled, rejected, failed, voided.
- `get_accounts()`: accounts with `agentic_allowed`; "Exactly one account is tradable by you"; it does NOT return
  reliable buying power. Buying power comes from `get_portfolio(account_number)`.
- `get_equity_positions(account_number, cursor?)`: symbol, quantity, average cost, per-position holds.

## Decisions

**D1 (F1, F14, F6): one open-order book.** Every order Meowth sends gets a durable record (ref, symbol, side,
amount, first-sent time, broker order id if known, state). Until an order is terminal (filled, cancelled,
rejected, failed, voided, or proven never placed) it (a) reserves its cash and counts against the pot cap in
every `check_order` call, (b) blocks any new order for the same symbol and side (rebalance AND liquidate),
regardless of the calendar day, (c) is shown on the dashboard and in `status` as an open order. Buys that need
the proceeds of sells are held back (state "waiting for sells", no "refused" line) and are carried out
automatically once the sells are terminal, in the same monthly run, still through approvals and every limit.
With the PaperBroker everything fills at once, so practice behaviour and the existing tests are unchanged.

**D2 (F2, F3, F18): reconcile by order id, never by guessing.** Store the order id from the place answer and
reconcile with `get_equity_orders(order_id=...)`. An acknowledged order is never downgraded to "not found" by an
empty or unreadable lookup: it stays open. Remove the "same symbol and side, created later" fallback entirely.
For an order whose place call raised (no order id): state `uncertain`; `reconcile()` still queries
get_equity_orders (R11) and, only after that query succeeded, the same ref_id may be re-sent (the documented
idempotent retry); the re-send keeps the SAME ref_id on any later day (do not derive the live ref from today's
date for an order that is still unresolved). After each run and before any new order, compare the ledger's
positions with `get_equity_positions`; on any mismatch beyond a small share tolerance, or any uncertain order
older than one trading day, enter a durable "needs attention" state: no new buys (liquidation of positions the
BROKER reports must still be possible), a clear message on the dashboard, in the activity log and in Discord
saying what differs. Meowth leaves that state only when the books agree again or the owner deletes a
NEEDS_ATTENTION file after reading it. Cash sync: never invent a deposit or withdrawal while any order is open
or the positions disagree; fix the duplicate-id "matched" log; keep the dividend limitation documented.

**D3 (F5, F20): fail closed on every live answer.** A review passes only when the answer is an object in which
an `order_checks` key is found (at top level or directly under `data`) and it is an empty list. Anything else
(missing key, non-empty list, text, `{}`) places nothing and reports status 'rejected' with the reason. Check
that this is still what the locked R10 acceptance tests expect before finalising; if a locked test needs
another clean shape, support exactly that shape too and say so. Record `customer_approval_required` when
present: such an order is "waiting for approval in the Robinhood app" (open, reserved, see D1). Parse accounts,
portfolio/buying power, positions, orders, quotes and bars strictly from the expected place in `data`; an
account record without a number, or a number field found "somewhere", is a failure, not a pass. `doctor
--broker` must call only the read-only tools (accounts, portfolio, positions, orders list, quotes, historicals,
trade-approval setting), check each answer against the expected shape, print one PASS/FAIL line per tool with
what was missing (never printing account numbers, balances or tokens), and exit non-zero on any FAIL. Live mode
refuses to start until a `doctor --broker` run has passed on this home for this version (store a small marker
file in data/). This is in addition to the three R27 conditions, not instead of them.

**D4 (F4, F8, F15): commands on a live home.** A home whose config says live never uses the practice book for
any trading command. If live selling or buying is impossible the command says why, does nothing and exits
non-zero. `status()["mode"]` must never present real positions as pretend: when the live gate fails at run time
the dashboard shows a distinct state ("LIVE, PAUSED: <reason>") while `status()["mode"]` keeps its contract
values for a home that has never been live (check the locked R18/R27 tests for what they require; satisfy them
and add an extra status key such as `live_paused` rather than changing documented keys). The dashboard and CLI
report a refused or failed liquidation as failed (and the API result says per order what happened). One
trading process per home: `rebalance` and `liquidate --yes` take the same OS lock as `run`, or, when `run` is
active, hand the request to the running process (a request file it picks up) rather than opening a second
broker session. Real orders are sent only while the regular market is open (use the scheduler's calendar,
including early-close days ending 12:30 New York for the window); outside hours the live commands refuse with a
plain message; practice mode is exempt. Reconnect to the MCP server with bounded exponential back-off (cap
15 minutes, no order placement retried inside the client), and reconcile before doing anything else after a
reconnect.

**D5 (F7): approvals bind one order.** An approval covers one fund, one side and one amount (dollars for buys;
for sells the dollar value or share quantity that was shown), with a small tolerance (2% or $1, whichever is
larger); an order outside that needs a new approval. An approved approval must be used within the same New York
trading day it was approved on (or within ttl_seconds of the request, whichever is earlier); after that it is
void and a fresh approval is requested. Stop then Resume does not revive old approvals. Keep the ApprovalStore
public behaviour the locked tests check (R13) intact.

**D6 (F8d, F9, F13): the monthly run converges and catches up.** The month is "done" only when a rebalance has
actually completed (plan empty or every remaining difference below min_trade_usd, no open orders). Until then
Meowth tries again on any trading day of that month inside the window (so a PC that slept through the first
trading day catches up the next day), with a bounded schedule for every broker call (history fetch at most once
per 10 minutes, at most 12 times a day). Each skipped attempt writes one clear activity line with the reason,
not one per tick. If the month ends unfinished, say so on the dashboard and in Discord. README: tell the owner
the PC must be awake during market hours for a rebalance, and how to stop Windows from sleeping.

**D7 (F10, F23): honest prices.** Practice mode without a broker connection uses the frozen bundled prices: say
so plainly on the page ("Practice prices: bundled sample, last updated <month>. Not live.") and in the README,
and warn when the newest month in the history is older than last month. Real prices for practice need the
read-only Robinhood connection: make that a documented, supported option (quotes + month bars only, no account
tools needed beyond what the client requires), switched on by the same setting as now. In live mode take ALL
months needed for the signal (at least 14) from `get_equity_historicals(interval="month")` in one consistent,
split-adjusted basis when the connection is available, instead of appending raw months to the dividend-adjusted
bundled file; fall back to bundled-plus-cache only with a visible warning. Document in DESIGN.md and README that
live signals use prices not adjusted for dividends, which slightly lowers the score of bond and property funds
compared with the backtest.

**D8 (F11): no implicit home.** `--home` is required for every command (also accept the environment variable
MEOWTH_HOME). Without either, print a one-line explanation and exit 2. Check the locked CLI tests first; they
pass `--home`.

**D9 (F12, F22, F24): layperson-proof start-up.** `start_meowth.bat` and `restart_meowth.bat` keep the window
open on any failure; errors name the file and the fix ("config.toml line 34: ..."), and go to the log. CLI
commands log to their own file. `restart_meowth.bat`: if the old process did not stop, do NOT start a second
copy and do not delete the request; tell the owner to close the old window.
ALSO (orchestrator finding O1): on the owner's PC the layout is `C:\AI Agent\Meowth\` (home: CURRENT, .env,
config.toml, data\, logs\, the .bat files) next to `C:\AI Agent\Meowth_v1.0.0\` (code, with its own .venv made
by setup_and_test.bat). CURRENT holds one line, the code folder's NAME. The .bat files must therefore look for
the code folder first as a SIBLING of the home folder (`%HOME_DIR%\..\%CURRENT_NAME%`), then inside the home
folder, then the home folder itself. Python comes from `<code folder>\.venv` first, then `<home>\.venv`.

**D10 (F16): caps that cannot be met.** Do NOT clip or split orders (the per-order cap stays a hard refusal, and
the locked tests rely on that). Instead add a pure helper that lists settings that can never be carried out
(for example core_weight x pot cap, or pot cap / top_n, above max_order_usd) in plain words; show its messages
in `doctor`, at start-up, in `rebalance` output and on the dashboard; the refusal line for such an order says
which setting to change. The proposal writer must never propose a core_weight step that the current caps would
refuse; it names the cap to raise instead. Fix the README wording about trying 0.5.

**D11 (F17, F19, F21): minors.** Retry the daily snapshot later the same day. Discord adapter keeps retrying
with capped back-off for as long as Meowth runs and shows "phone approvals offline" on the dashboard. `open`
must not print the token: print the plain address, open the browser with the token, and offer `--show-link`
for the rare case it is needed. Keep `data/mcp_auth.json` out of logs and backups, restrict it to the current
user where the OS allows, and document in the README that it holds the Robinhood sign-in and must not be
shared. DEBUG logging must not enable third-party debug loggers. Never send a dollar amount below $1.00.

## Tests you must add (tests/unit only)
Add a fake broker whose orders do NOT fill in the same call (queued, partially filled, filled later, lookup
failing, place raising) and cover with it: D1 (cap and duplicate guard across days, buys after sells), D2
(order-id reconcile across UTC midnight, no guessing, position mismatch pauses), D3 (every unclear review shape
places nothing; the two fixture files parse), D4 (live home never touches the practice book; refused
liquidation reported as failed), D5, D6 (catch-up next day; bounded history calls), D8, D10. Keep them fast.

## What to hand back
A disposition table: finding -> fixed / partly fixed / not fixed, with file and the test that proves it; the
full test counts from `run_checks.sh <workspace> block tests`; the backtest numbers (must be unchanged); and an
updated docs/DESIGN.md (assumptions list corrected). Anything you could not do, say so plainly.


---

<!-- Stage 3: review round 2 (verification): REVIEW_round2.md -->

# Meowth 1.0.0: review round 2 (Stage 3 verification, findings only)

**Verdict.** Practice mode: **ready** (nothing found that is unsafe with pretend money; G7 and G13 will annoy the owner and are cheap to fix first). Supervised live shake-down: **not yet**. G1 is a hole in the kill switch and must be fixed before any real order. G2 to G4 should be fixed before the shake-down too, because they decide what happens the first time Robinhood answers in a shape nobody has seen. Unattended live: after G1 to G6 and after the shake-down has confirmed the items in G14.

Scope: I read `STAGE3_DISPOSITIONS.md`, the whole 4,509-line diff and the current files, and judged against D1 to D11. Suite: 544 passed. Probes are in `/tmp/probe` (`fakes2.py`, `world2.py`, `p2_*.py`), with my own fake broker in the strict shapes (answers under `data`, empty `order_checks`, placed orders carry an id and a different ref_id). Same prohibitions kept. Not runnable here: the `.bat` files (no Windows), `mcp_client.py` and the Discord adapter (packages not installed); those are judged by reading.

## Resolution of round-1 findings

| Id | Status | Evidence |
|---|---|---|
| F1 | resolved | Reproduced: day 2 and day 3 give `open`, 300 USD sent in total, `reserved_usd` 300; uncertain orders keep their ref across days (3 distinct refs in 6 place calls, 3 broker orders). Hole: G1. |
| F2 | resolved | Reproduced: across UTC midnight the order stays `submitted`, lookup is by `order_id`, fill recorded once, cash sync 0.0, 12 order events instead of growing. Empty or odd order lists leave it open. |
| F3 | resolved | Fallback match removed. Reproduced: ledger 1.0 share each, broker 1.0 each, 3 fills. |
| F4 | resolved | Reproduced: `liquidate --yes` and `rebalance` on a live home without a connection print why, trade nothing, exit 1; practice book untouched. |
| F5 | resolved (per D3) | Reproduced: `{}`, prose, `messages`, `can_submit false`, deeper nesting, null all rejected, nothing placed. Only an empty `order_checks` list passes. Other alert-like fields beside it are ignored: see G14. |
| F6 | resolved | Reproduced through the loop: sell, then the buy is asked for and filled, month finishes. Two approval rounds, as the README now says. |
| F7 | resolved | Reproduced: a 12 USD approval does not cover a 112 USD sell; approvals are void the next day. Leftovers: G8, G10. |
| F8 | partly | (a) reconnect loop added, reading only. (b) reproduced: `mode` stays `live`, `live_paused` true. (c) reproduced: API `ok: false`, `failed: 3`, page text reads it. (d) **not resolved**: G3. |
| F9 | resolved | Reproduced: start on the second trading day catches up; README covers sleep and Seattle hours. Undermined by G3. |
| F10 | resolved | Page, CLI and README say "bundled sample ... Not live", with a staleness warning; read-only price option documented. |
| F11 | resolved | Reproduced: no `--home` gives one line and exit 2; nothing created in the parent folder. |
| F12 | partly | Window stays open (reading); TOML errors name the file and are logged. Still wrong: G13. |
| F13 | resolved | Reproduced: 12 history calls in a full simulated window of 3,960 ticks, one activity line. |
| F14 | resolved | Reproduced: second liquidation gives `open`, one sell sent. |
| F15 | resolved | Reproduced with two real processes: second `run` exits 3, `liquidate --yes` is handed over and answered. Market-hours refusal by reading and unit. Leftover: G9. |
| F16 | resolved (per D10) | Reproduced: refusal names the setting to raise; proposal suggests `max_order_usd: 200` instead of a refused step. |
| F17 | resolved | Reproduced: failed first try, point written 12 minutes later. |
| F18 | resolved (per D2) | Reproduced: no sync while an order is open or books differ; unique ids; log only when stored. Dividend and buying-power limits documented. |
| F19 | resolved | Reading: retries for ever with capped back-off, state shown on the page. Never connected. |
| F20 | resolved | Strict parsers; both real samples parse (SPY October close 755.72); doctor covers seven read-only tools and removes its marker on every run. |
| F21 | resolved | Reproduced: `open` prints no key unless `--show-link`. Owner-only file rights and logger levels by reading. |
| F22 | partly, worse in one case | No second copy is started any more. New: G7. |
| F23 | resolved (per D7) | One split-adjusted history from the broker, documented. New: G5, G11. |
| F24 | resolved | `live_book` guard beside the unchanged default, `cli.log`, early closes, 1 USD minimum. |
| O1 | resolved by reading | Sibling folder wins over inside-home, then the home itself; Python from the code folder's `.venv` first. Not executed. |

## New and remaining findings

**G1. STOP does not stop a re-sent buy.** Blocker. Reproduced.
- Where: `engine.py` 690-693 and 814-826. A planned order whose fund and side has an open book entry goes to `_continue_open`, and a `not_found` entry is sent again straight through `_send`. `risk.check_order` is never called on that path, so the STOP file, the daily order limit and the needs-attention hold are all skipped.
- Reproduction (`p2_b.py`): place call fails on attempt 1 (three `uncertain` buys, nothing at the broker). STOP file created. Attempt 2: `[('GLD','buy','submitted'), ('QQQ','buy','submitted'), ('SPY','buy','submitted')]`, three real buys at the broker with STOP present.
- Violates R16 and R-SAFE-6. Fix must achieve: every buy that reaches the broker, first send or re-send, passes the same checks.

**G2. An order answered without an order id is re-sent on every attempt, without limit.** Major; settle before the shake-down. Reproduced.
- Where: `broker.py` 558-565 and 678-695, `engine.py` 821-826.
- By the confirmed facts our ref_id can never be found in the order list, so `uncertain` without an id always becomes `not_found`, and the next attempt (every 1 to 5 minutes in the window, every trading day) places again. The only protection is Robinhood de-duplicating by ref_id.
- Most likely trigger: the account needs approval in the Robinhood app. That place answer is unconfirmed and may carry an approval and no `id`.
- Reproduction (`p2_d.py`, review says `customer_approval_required`, place answer has no id): 5 attempts give 15 place calls. With a broker that does not de-duplicate that is 15 waiting requests; with one that does, 3 requests and a place call per fund on every attempt for ever. The book shows `uncertain`, `waiting_in_app: True` and never settles.
- Fix must achieve: a bounded number of re-sends, then needs-attention; an order waiting in the app is held open, not re-sent.

**G3. The month is declared "finished" when nothing was done (F8d not resolved).** Major. Reproduced, three ways.
- Where: `runner.py` 215-237 and 296-313 decide "done" from result statuses; `engine.py` 639-643 returns `[]` for "skipped".
- (a) One failed account check at 10:00: `done: 2026-12` at once, the planned swap never happens.
- (b) One failed review call (`rejected`): activity says "Monthly rebalance for 2026-11 finished", 300 USD stays in cash all month, 0 place calls. Same right after the owner approved.
- (c) Orders cancelled at the broker: next attempt `skipped`, month "finished", nothing re-placed the next day.
- D6 asked for done only when the plan is empty or below `min_trade_usd` with no open orders. Fix must achieve exactly that test, and a skipped attempt must not look like an empty plan.

**G4. A stuck open order can never be cleared.** Major. Reproduced.
- Where: no code path closes a book entry except the broker's answer (`broker.py` 568-611, 692-695).
- Cases: a `not_found` buy whose fund left the plan; a fill whose fields cannot be read (stays `submitted`); the G2 case.
- Reproduction (`p2_h.py`): three `not_found` buys, the next month's targets differ. `reserved_usd: 300.0` for ever, the new month's buys are `refused`, `done month: None` (attempts every 5 minutes indefinitely). After the owner deletes NEEDS_ATTENTION as the file tells them, it is not raised again and Meowth sits there with no alert.
- Fix must achieve: a documented owner action to settle or dismiss one book entry after checking Robinhood, with the positions comparison as the safety net.

**G5. A gap in one fund's price history sells that fund.** Major. Reproduced.
- Where: `app.py` 333-347. A fund without 13 consecutive months is dropped from the signal, so its target becomes zero.
- Reproduction (`p2_j.py`): SPY held, one SPY bar missing (an interpolated bar is skipped the same way). Result: pending `('sell', 'SPY', 100.0)`; with a raised threshold it would sell without asking. The request text says only "monthly rebalance".
- Fix must achieve: incomplete data for a held fund means no order for it and a visible warning.

**G6. Liquidate during an unfinished month is undone by the monthly run.** Major. Reproduced.
- Where: `runner.py` 239-313 keeps planning until done; `engine.liquidate` does not affect it.
- Reproduction (`p2_m.py`, threshold above the order size): owner liquidates on Nov 2; on Nov 3 GLD and QQQ are bought again, SPY on Nov 4. With the default threshold the owner gets fresh buy requests within minutes instead.
- A month can now stay unfinished for weeks, so this window is wide. Fix must achieve: an owner liquidation ends the month's run (or sets Stop) until the owner resumes.

**G7. `restart_meowth.bat` cannot restart after an unclean stop.** Major. Reading.
- Where: `restart_meowth.bat` lines 7-21. It waits for `data\meowth.pid` to disappear. Closing the window with X, a crash or a power cut leaves that file behind, so every run waits 60 seconds and ends with "close the old Meowth window, then run this file again". Only `start_meowth.bat` works then, and nothing says so.
- Fix must achieve: tell a dead process from a live one (the lock or the heartbeat age), or name `start_meowth.bat` in the message.

**G8. Approvals only count when given between 7:00 and 12:30 Seattle time; the page says otherwise.** Minor to major; this is a consequence of D5 and I think the decision needs a second look. Reproduced.
- Where: `engine.py` 474-485; `app.js` 350 ("Approved. Meowth places the order in the next trading window").
- (a) `p2_i.py`: three requests approved at 18:00 Seattle time are void the next morning and asked again. An owner who answers in the evening never gets an order through.
- (b) `p2_h.py`: `rebalance` from the command line after the month is done creates a request; the owner approves; nothing happens for the rest of the day (`approved and unused: 1`), because the loop only works on unfinished months.
- Fix must achieve: either an approval stays good until the next window closes, or every place that asks says plainly until when it is valid; approved requests outside the monthly run are carried out or refused visibly.

**G9. Hand-over request files are not checked for age and survive a restart.** Minor. Reproduced.
- Where: `runner.py` 127-149 and 372-398.
- `p2_h.py`: a file "asked" 80 days earlier is carried out at the next tick (everything sold). The `id` inside it is used in a file name: `../../planted` wrote `planted.result.json` into the home folder. Ctrl+C while the command waits leaves the request behind; `run` does not clear the folder at start.
- Fix must achieve: ignore and delete requests older than the wait time, clear the folder at start, take the answer's name from the request's own file name.

**G10. A voided approval can still be used the same day.** Minor. Reproduced.
- Where: `engine.py` 531-534 treats "consumed" as "sent", but voiding also consumes.
- `p2_g.py`: log says "Approval for sell SPY is void ... a new one is needed"; the price moves back and the sell is filled with no new approval. Also: Stop then Resume on the same day uses the earlier approval, while the README says it is void.

**G11. The price history can switch source in the middle of a month's run.** Minor. Reproduced (mechanics).
- Where: `app.py` 350-364.
- `p2_i.py`: history call fails at 10:00, the bundled file is used and three funds are bought; ten minutes later the broker history is read and the plan is to sell all three and buy three others. In live this needs the bundled file to reach last month, which is true only in November 2026, the planned first live month. In practice with real prices it can happen any month.
- Fix must achieve: one source per month once an order has been requested.

**G12. NEEDS_ATTENTION clears itself while the difference still exists.** Minor. Reproduced.
- Where: `engine.py` 293-297 skips every fund that has an open order.
- `p2_k.py`: broker holds 2 TLT the ledger does not know. Liquidating TLT puts an order in flight; `check_books` returns `[]`, the owner is told "the books agree with Robinhood again", and a GLD buy goes out while the TLT sell is still open. The pot cap still held, because it counts the broker's quantities.

**G13. Start-up and status messages.** Minor. Reproduced.
- `config.py` 107 reuses the variable that holds the file name, so validation errors read `error: core_weight: pot_cap_usd must be zero or more` (the prefix is the last key in the file). Line 110 names no file.
- `run` and `status` print a full Python traceback on the console before the plain sentence.
- `status` on a healthy live home always prints "live, PAUSED (... this command does not open the broker connection)" and "nothing is traded".

**G14. Still unproven against the real service (shake-down checklist, not defects).**
- The place answer: where the order id sits, and what it looks like when approval in the app is required (decides G2).
- That Robinhood really de-duplicates a repeated place call by ref_id, and for how long. D2's retry rests on this alone.
- Fill fields `cumulative_quantity`, `average_price`, `fees`: with other names every filled order stays open (reproduced: fails closed, then G4).
- Whether a review can carry a warning outside `order_checks`; `error` and `warnings` beside an empty list currently pass.
- Key names for positions, buying power and the paging cursor. `doctor --broker` checks these, but cannot check any order answer.
- Reconnect, including whether a lapsed sign-in opens a browser window on every attempt.

## Tests

The new unit tests are real (I read `test_live_orders.py` and `test_app_loop.py`): they use a non-filling fake and cover D1, D2, D5 and catch-up. Gaps that let G1 to G6 through: no test re-sends with STOP present; none has a place answer without an id; "month done" is only tested on the happy path and with Stop; no test for a book entry that cannot finish, for a dropped fund that is held, or for liquidation in an unfinished month.


---

<!-- Orchestrator decisions on round 2: STAGE3_DISPOSITIONS_round2.md -->

# Stage 3, round 2 (the last remediation round): orchestrator dispositions on REVIEW_round2.md

Read `docs/REVIEW_round2.md` first. G1-G13 are ACCEPTED. Decisions below. Same rules as round 1: contract and
locked tests unchanged, `tests/acceptance/` read-only, never read `heldout/`, no signature or default changes,
everything stays green, backtest numbers unchanged. Write a unit test for each fix (the reviewer lists the gaps
under "Tests").

**E1 (G1, blocker).** There is exactly one function through which an order reaches the broker, for a first send
and for every re-send, in rebalance and in the loop. It always runs `risk.check_order` (STOP file, daily count,
caps with reservations) and the needs-attention hold for buys first. A re-send does not count twice against the
pot (it replaces its own reservation), but it does count as an order for the daily limit.

**E2 (G2).** If the review answer said `customer_approval_required` (true), the placed order is "waiting in the
Robinhood app": it is held open and reserved, it is NEVER re-sent, and the dashboard/Discord say "approve or
decline it in the Robinhood app". It is resolved only by a broker answer that carries its order id, by the
positions comparison showing the shares arrived (then needs-attention asks the owner to settle it, see E4), or by
the owner settling it. For any other order whose place call gave no order id: at most 2 re-sends in total (same
ref_id, each only after a successful orders query, at most one per trading day), then needs-attention. Never an
unbounded loop.

**E3 (G3).** "Month done" is decided by one test only: a fresh plan (from a usable history and readable books)
is empty or every difference is below min_trade_usd, AND there is no open order, AND no approval is pending or
approved-but-unused for this month's orders. A skipped attempt (failed account check, failed review, broker
unreachable, market closed, needs-attention, STOP) is never "done"; `Engine.rebalance` must let the loop tell
"skipped" from "empty plan" (an extra attribute or method is fine; do not change the documented return type).
Orders cancelled at the broker are planned again on the next attempt.

**E4 (G4): owner commands for a stuck order.** Add `python -m meowth orders --home <folder>` (lists every open
book entry: ref, fund, side, amount, state, first sent, order id if any, plain words on what it is waiting for)
and `python -m meowth settle --home <folder> --ref <ref> --cancelled --yes` /
`... --filled --quantity Q --price P [--fee F] --yes` (the owner states what Robinhood shows). Without `--yes`
it only prints what it would record. Both write an activity line "settled by owner" and go through the running
process when one is active (same hand-over as liquidate). The positions comparison stays the safety net: after
a settle, the books must agree or needs-attention stays. Show the exact command to run in the NEEDS_ATTENTION
file text and on the dashboard next to each stuck order. When NEEDS_ATTENTION is deleted but a stuck entry
remains, say so again once per day (never silent).

**E5 (G5, G11): history must be whole.** At application level (not in the pure strategy function): if any fund
on the allow-list lacks a complete, gap-free run of the months the signal needs from the source in use, there
is NO rebalance on that attempt (no sells either) and one warning names the fund and the missing month. The
source (bundled or broker) is fixed for a month as soon as the first order of that month has been requested;
it is recorded and never switched mid-month.

**E6 (G6): an owner liquidation ends the month.** After any owner liquidation (CLI, dashboard or Discord, one
fund or all) the application marks the current month's run as ended: no further automatic buying this month.
The page and the activity log say so and say how to start again (`python -m meowth rebalance`, which reopens
the month). Do this in the application/loop layer, not inside `Engine.liquidate` (the Engine's documented
behaviour and tests stay as they are).

**E7 (G7).** `restart_meowth.bat` tells a dead process from a live one (the home lock is free, or health.json is
older than 3 minutes): if dead, it removes the stale pid file and starts normally. Every dead-end message names
the next thing to double-click.

**E8 (G8, G10): approval validity, second look at D5.** An approved approval is valid until the CLOSE of the
next trading window that begins after the approval was given (so an Approve in the evening is used the next
morning), provided the order is still for the same fund, side and amount within the D5 tolerance. Otherwise it
is void. A void approval is a distinct final state: it can never release an order, the same day or later
(void is not "sent"). Stop then Resume: approvals given before the Stop are void (as the README says). Every
place that asks for approval (page, Discord, CLI) says until when the approval will be good, and the page text
after pressing Approve says when the order will go out. An approved request outside the monthly run (for
example from a manual `rebalance`) is carried out in the next window by the loop or refused visibly; never
left "approved and unused" without a message.

**E9 (G9).** Hand-over requests: ignored and removed when older than the caller's wait time (use a timestamp the
running process sets when it first sees the file plus the request's own time; reject requests dated in the
future or older than 2 minutes), the folder is cleared at start-up, the answer file name comes from the request
file's own name (validated against a strict pattern, never from a field inside it).

**E10 (G12).** Needs-attention is cleared only when every fund agrees with the broker, counting funds with open
orders as "not yet known" (neither agreeing nor clearing). While a difference exists, no buy for any fund.

**E11 (G13).** Fix the wrong key name in validation errors; every config error names the file; no Python
traceback on the console for expected errors (tracebacks go to the log only); `status` on a live home says
"live (this command shows the saved books and does not contact Robinhood)" instead of "PAUSED".

**E12 (G14).** Treat a non-empty `error`, `errors`, `warnings` or `alerts` beside `order_checks` as not clean
(fail closed). Add a README section "First live run: shake-down checklist" listing exactly the unproven items in
G14 and what the owner will see for each (rejected order, order stays open, needs-attention), and state there
that live mode in 1.0.0 is for a supervised first run: the owner watches the first monthly run in live mode.

## Two behaviour failures from verification (Stage 4, debug round 1). No test code is shown; fix the behaviour.

**H1. Approvals created by `Engine.rebalance(now=T)` must be requested at time T.** Today the engine stamps them
no earlier than the real clock. Effect seen: with ttl_seconds=60, `rebalance(now=T)` then
`approvals.approve(id, "owner", now=T+120s)` returns True; it must return False (expired), and the order must
stay unsent. Use the `now` the engine was given, everywhere, for request times and expiry. (When `now` is None
the real clock is used, as before.)

**H2. An approval that has already been consumed by someone else must not release an order.** Effect seen:
`rebalance(now=T)` creates a pending approval; the owner approves it; `approvals.consume(id)` is called outside
the engine and returns True; then `rebalance(now=T+60s)` still sends the order to the broker. It must send
nothing: only the engine's OWN successful `consume()` call (returning True at that moment) releases an order.
An approval found already consumed is treated like a void one (a new approval is needed). Check that this does
not reopen a double-send after a crash between consume and submit: in that case the order was not recorded as
sent, so it needs a new approval, which is the safe side.

## Hand back
Disposition table (G1-G13, E12, H1, H2: fixed / partly / not fixed, file, test), test counts from
`run_checks.sh <workspace> block tests`, backtest numbers, updated DESIGN.md and README.md. Say plainly what is
not done.


---

<!-- Stage 5: final review, round 1: REVIEW_final.md -->

# Meowth 1.0.0: final review (Stage 5, findings only)

**Release verdict. Practice mode: release YES. Supervised live shake-down: allowed YES, on two conditions (below). Unattended live: NO.**

Conditions for the shake-down:
1. The Robinhood account holds no more than the pot cap. The re-send of an unconfirmed order rests on Robinhood's ref_id de-duplication, which is still unproven (reading c).
2. `settle` is used only after its preview (run it without `--yes` first). A wrong entry cannot be taken back (K1).

Unattended live stays NO until the shake-down has answered the README checklist (above all: does a placed order come back with an order id, also when approval in the Robinhood app is on) and K1 is fixed.

Scope: `STAGE3_DISPOSITIONS_round2.md` (E1 to E12, H1, H2), the whole 1,749-line diff, suite run (592 passed). Probes re-run and new ones in `/tmp/probe` (`p2_*.py`, `p3_*.py`). `.bat` files, `mcp_client.py` and the Discord adapter are judged by reading, as before. Same prohibitions kept.

## Resolution of G1 to G13

| Id | Status | Evidence |
|---|---|---|
| G1 | resolved | One `broker.submit` call site (`engine.py` 724), behind `risk.check_order`. Reproduced: with STOP on, the re-send is `refused` ("STOP file present"), 0 orders at the broker; after Resume it goes out once. A re-send counts for the daily limit (refused with the limit reached, sent the next day). |
| G2 | resolved | Reproduced. In-app approval, no order id: 1 place call per fund over 5 attempts, held open with "approve or decline it in the Robinhood app". No id, no app approval: 3 sends per fund in total (first, one the same day, one the next day), then needs-attention and no more over six trading days. |
| G3 | resolved | Reproduced, all three: failed account check gives "this try did nothing", month stays open, swap proceeds 10 minutes later; failed review is tried again the next day; orders cancelled at the broker are placed again the next day. "Done" comes only from `month_settled`. |
| G4 | resolved | Reproduced: `orders` lists them, `settle --cancelled` (preview, then `--yes`) clears three stuck buys, reservation drops to 0, the month finishes. After the owner deletes NEEDS_ATTENTION a "Still unresolved" notice is sent once a day. New: K1. |
| G5 | resolved | Reproduced: SPY held, one month missing. No sell, no order at all, page says which fund and month. |
| G6 | resolved | Reproduced for the command line and for a dashboard-style liquidation: nothing is bought again, the page says how to restart; a manual `rebalance` reopens the month and the loop finishes it. Leftover: K3. |
| G7 | resolved by reading | New `running` command (run here: no process gives exit 1 and removes the stale pid file; live process gives exit 0). The .bat uses it before and after waiting. Not executed on Windows. |
| G8 | resolved | Reproduced: a yes at 18:00 Seattle time is used the next morning; a request from a manual `rebalance` in a finished month is carried out in the next window, none left unused. Page, CLI and Discord say until when a yes is good. |
| G9 | resolved | Reproduced: wrong file name, 121 s old, dated in the future, older than its caller waited, unreadable date: all removed, nothing traded, nothing written outside the folder. A fresh request is carried out and answered under its own file name. Folder cleared at start. |
| G10 | resolved | Reproduced: after "void", the price moving back gives a new request, not a fill. Stop then Resume the same day: the earlier approvals are void, three new requests. |
| G11 | resolved | Reproduced: history call fails, bundled used, source logged and fixed for the month; the later broker history changes nothing. |
| G12 | resolved | Reproduced: with a TLT order in flight the attention stays, buys are refused; it clears only after the sell filled and the books agree. |
| G13 | resolved | Reproduced: `error: config.toml: pot_cap_usd must be zero or more`; no traceback on the console; `status` on a live home says "live (this command shows the saved books and does not contact Robinhood)". |
| H1 | resolved | Reproduced: request stamped at the engine's `now`; approve 120 s later with ttl 60 returns False. |
| H2 | resolved | Reproduced: approval consumed outside the engine, next rebalance asks again, 0 fills. |
| E12 | resolved | `error`, `errors`, `warnings`, `alerts` beside `order_checks` fail closed; README has the shake-down checklist and says 1.0.0 live is a supervised first run. |

## The seven readings

- **(a) Denied counts as decided; refused, rejected and cancelled keep the month open.** Safe. A limit refusal reaches no broker order tool; a rejected or cancelled order is tried again once per trading day, not every 5 minutes (same-day guard). Two things to know: with a raised approval threshold an order the owner cancels in the Robinhood app comes back the next trading day; and settings the caps can never meet keep the month open all month (about three position reads per attempt in live).
- **(b) Left-over requests withdrawn and unused approvals voided when the plan is empty and nothing is open.** Safe. It only touches this month's requests for orders that are no longer planned, and each gets an activity line.
- **(c) Re-sends: first the same day after a successful look-up, then one per day, two in total.** Safe as a bound (reproduced: 3 sends at most). Safe for money only if Robinhood de-duplicates by ref_id: against a fake that does not, and that never returns an id, the three sends became three real orders per fund. Hence shake-down condition 1, and: if the first live order comes back "uncertain", press Stop and look in the app.
- **(d) Needs-attention from the third trading day for a not_found order with re-sends left.** Safe. The money stays reserved and the order is listed meanwhile, and if the shares arrive without confirmation attention is raised the same day (reproduced).
- **(e) Liquidation detected from ledger sells in a tick step; manual rebalance reopens.** Safe, with the small gap in K3.
- **(f) `settle --yes` records nothing under DRY_RUN and works without a connection.** Safe (reproduced both; the books are compared at the next connection; a second booking of the same order is refused).
- **(g) Hand-over requests judged by their own `asked` time, at most 2 minutes old.** Safe (reproduced). Anyone who can write the file can also run the command, so nothing is gained by forging the time.

## Remaining findings

**K1. A wrong `settle` cannot be corrected, is not checked for plausibility, and the suggested command leads with `--cancelled --yes`.** Major. Reproduced (`p3_b.py`).
- Where: `engine.py` `settle_order` and `settle_command`; README line 96; the NEEDS_ATTENTION text and the page copy the same command.
- (1) An order the broker had acknowledged and filled (fill fields unreadable) is shown as stuck with `settle ... --cancelled --yes` first. Running it records "cancelled". The safety net works (attention: ledger 0.0000, Robinhood 1.0000), but `settle --filled` then answers "no open order with that reference". The position stays outside the books for good.
- (2) A typo, price 1 instead of 100, is accepted for a 100 USD order. Selling that fund later shows `lifetime income 99.0` that never existed. The ledger is append-only and has no reversing entry.
- (3) The page offers the command for every `uncertain` or `not_found` order at once, also while Meowth is still looking it up or the order waits in the Robinhood app.
- Not misusable to hide a position from the pot cap: the cap counts the broker's own quantities.
- Fix must achieve: suggested commands without `--yes` and without assuming "cancelled"; refuse a filled amount far from the order's amount unless explicitly overridden; a way to reverse a settlement; show the command only when Meowth has stopped trying.

**K2. With approval in the Robinhood app on, every order may need a hand-typed settlement.** Major for unattended use; a shake-down question, not a code defect. Reading plus the G2 probe.
- If the place answer in that flow carries no order id, the order can only be closed by the owner typing quantity and price (E2). That is three or more hand entries per month, each exposed to K1. Find out in the shake-down; if no id comes back, live with in-app approval is not practical in 1.0.0.

**K3. A liquidation that lands inside a running monthly attempt can be followed by one more buy.** Minor. Reading.
- Where: `runner.py` `monthly` checks "ended" at its start; `liquidation_upkeep` runs earlier in the same tick. A dashboard liquidation between that check and `runtime.rebalance` is not seen until the next tick. Practice fills at once, so the attempt can buy again; in live the sells are still open, so buys wait. The window is one attempt (milliseconds in practice) every 1 to 5 minutes.

**K4. Small items.** Minor. Reading.
- Discord shows "good until" in UTC; the page shows local time. The time shown is never later than the real limit.
- A month kept open by an unreachable setting or by needs-attention makes about three position reads every 5 minutes of the window for the rest of the month. Bounded, but more than needed.

## Checked for in this diff and not found

- No order path that skips `risk.check_order`: first send, re-send and liquidation all go through `_send`.
- No double-counted or leaked reservation: facts are recomputed from the book before every check; a re-send excludes only itself (cash 0.0, invested 300.0 before and after); cancel and settle release.
- No unbounded loop against the broker: re-sends are capped, history requests capped, same-day guards on rejected and closed orders.
- Page texts for approvals, open orders, liquidation result and month state match what the code does, except the settle prompt in K1.


---

<!-- Stage 5: final review, round 2: REVIEW_final_round2.md -->

# Meowth 1.0.0: final review, round 2 (findings only)

**Release verdict. Practice mode: release YES. Supervised live shake-down: allowed YES. Unattended live: NO.**

The one shake-down condition left is the account holding no more than the pot cap (Robinhood's ref_id de-duplication is still unproven). Unattended live stays NO until the shake-down has answered the README checklist; the open question from K2 (does a placed order come back with an order id when approval in the Robinhood app is on) is unchanged by this round.

Scope: the whole 576-line diff and the current files; suite 605 passed; probes `p4_a.py`, `p4_b.py`, `p4_c.py` in `/tmp/probe`. Same prohibitions kept. No blocker or major finding remains.

## K1, K3, K4

| Id | Status | Evidence (all reproduced unless noted) |
|---|---|---|
| K1a | resolved | Suggested text gives both forms, neither with `--yes`: "... --cancelled (if the app shows it cancelled or not at all) OR ... --filled --quantity Q --price P ... add --yes only after reading the preview". No `--cancelled --yes` left in the NEEDS_ATTENTION file or the README. |
| K1b | resolved | 1 share at 1 USD for a 100 USD order: preview says "$1.00. That does NOT fit the order. It would be refused", and `--yes` records nothing. 0.91 shares at 100 fits, 0.89 does not. `--force` records it and the activity line carries `forced`. |
| K1c | resolved | Wrong `--cancelled`, then `--undo` (preview, then `--yes`): order back as `submitted`, reservation back to 300, then settled as filled. A forced wrong price undone: cash, positions, realized profit and lifetime income identical to before. Undo is refused after a later sale of that fund, and for a fill the broker itself reported. |
| K1d | resolved | Day 1: no command, `stuck` false. Day 3 (open more than a trading day): command shown. An unconfirmed order shows "Meowth is still checking this order" until re-sends are used up, attention is raised for it, or it is stale (reading for those three triggers). |
| K3 | resolved | A liquidation fired during an attempt waited for it, then sold everything; the month ended and nothing was bought again. A liquidation placed between the start of `monthly()` and the attempt (the old gap) is now seen: no buy. |
| K4 | resolved | A live month held open only by a setting: 12 position reads in a full 5.5 hour window of 3,960 ticks (before: about three every 5 minutes). Discord text reads "Tue 03 Nov 12:30 PST". |

## The five points asked

1. **Append-only and existing numbers.** Unaffected. A random 60-step script of buys and sells gives identical balances and summary on the old and the new ledger code. A reversal is a new row; UPDATE and DELETE still abort.
2. **Exact restoration.** Seven cases compared against a ledger that never had the fill, all exact for cash, quantity, cost basis, realized profit, lifetime income and summary: buy into an empty position; buy on an earlier position; buy after an earlier partial sale; partial sale; sale of the whole position; a buy followed by later buys of the same and another fund; a full sale followed by a later buy. A second reversal of the same fill returns False.
3. **Creating money, hiding a loss, double booking.** Not found.
   - Only an owner settlement can be undone; a fill the broker reported cannot ("no order with that reference has a settlement that can be undone").
   - Reversing a sale whose cash was spent is refused; reversing a buy after a later sale is refused.
   - Without an undo: an order settled as filled is not booked again when the broker later reports it filled (it is no longer reconciled; a direct `reconcile` returns the book entry). Ledger 1.0 share each, broker 1.0 each, 3 fills.
   - With an undo: the settled fill is reversed, the broker's fill is then booked once, and a further settle is refused because the order is no longer open.
   - What remains is the tolerance itself: a stated fill may be up to 10% off the order (more with `--force`), and the cash sync later books the gap as a deposit or withdrawal. That is the decided limit, not a way around it.
4. **Both orders open after an undo.** Safe. Reproduced with 600 USD in the account and a 300 USD cap: after the undo the book holds two GLD buys, 400 USD is reserved, needs-attention is raised for the old one, and over the next two days there are 0 new place calls and still one GLD order at the broker. Even with the attention file deleted the re-send fails the pot-cap check, because the other orders stay reserved. Over-reserving until the owner settles the old entry is the right side to err on.
5. **Deadlock.** None possible that I can find. Lock order is always trade lock, then ledger or approvals; nothing takes them the other way round, and the dashboard releases its own small lock before calling `liquidate`. The lock is re-entrant, so `rebalance` and `month_settled` inside the attempt are fine. A dashboard Liquidate now waits for a running attempt, including its broker calls; in live that can be the length of a broker time-out.

## Remaining findings

**L1. A summary for a period that holds only the reversal reads oddly.** Minor. Reproduced. A buy in October reversed in November gives for November: "Meowth recorded -1 fills: it bought -100.00 USD". The numbers are right over any period containing both; only the wording is strange (`ledger.py` `summary`).

**L2. `orders` from the command line can say "still checking" for an order the running Meowth has already flagged.** Minor. Reading. The flag set lives in the running process (`engine.py` `_flagged`); a separate `orders` process only sees the re-send count and the age. The NEEDS_ATTENTION file and the dashboard show the command in that case.

**L3. The plausibility check for a share-quantity sell uses the last price Meowth knows.** Minor. Reading. Without a connection that can be an old cached quote or the bundled close, so a correct entry may be called "does NOT fit" and need `--force`. The preview prints the comparison, so the owner can see why.

**Carried over, not a defect:** K2. If approval in the Robinhood app is on and the place answer carries no order id, each order ends with a hand-typed `settle`. The shake-down decides whether that is so.

## v1.0.1 final review (Reviewer seat, 2026-11-11)

Scope: `meowth/__init__.py` (version) and `tests/unit/test_cli_runner.py`. Diagnosis confirmed against CPython's
venv redirector and `subprocess` on Windows; ctypes `PROCESSENTRY32W` layout checked for x64 (568 bytes);
no assertion weakened (stronger on Linux); nothing touches anything outside the test's tmp folder.

| Id | Severity | Finding | Disposition |
|---|---|---|---|
| V1 | minor | Linux runs never exercise the SHUTDOWN stop path or the ctypes helper | deferred to v1.1 (stop with SHUTDOWN on every platform in this test) |
| V2 | suggestion | last-resort kill has a check-then-kill race (only after three failures in a row) | deferred to v1.1 (pin the pid with a process handle) |
| V3 | minor, pre-existing | `meowth open` shows a dead dashboard link after a hard stop (crash, closed window) | deferred to v1.1 (check the home lock in `cmd_open`) |
| V4 | minor, packaging | release metadata still said 1.0.0 | fixed in the release step (manifest, guide, README examples, home_template/CURRENT) |

Verdict: APPROVED (no blocker or major).

## 1.1.0 review (chat-20261112-meowth-1.1.0)

Stage 0 coverage check: C1-C11 and 10 gaps; the contract was clarified and the suites updated before locking.
Stage 2 code review: F1 (system prompt blocked the certification answer), F2 (non-UTF-8 files crashed the meter,
FleetBrain and doctor), F3 (damaged file renamed before the at-cap file was written), F4 (tries that may be billed
counted as $0; contract amended: pop_unrecorded_estimate / add_cost) - all major, fixed with regression tests;
F5-F9 minor, fixed; F10 accepted (worker thread wording); F11 not adopted (outside the contract).
Remediation round 1 verified: F1-F9 resolved. New: N1 (staleness drop hit Claudia and safety words), N2 (usage of
a 200 without content), N3 (YES/NO allowance too general) - fixed in round 2.
Final review: APPROVED, no blocker or major. Suggestions kept for later: Z1 (block bare YES:/NO: lines in ordinary
chat in code, not only in the prompt), Z2 (limit safety-word priority to #meowth; mention it in the guide).
Still deferred from 1.0.1: V1 (SHUTDOWN stop path on Linux test runs), V2 (pid race in the last-resort kill).
V3 (open after a hard stop) is fixed by R42.
