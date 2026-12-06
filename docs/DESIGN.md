# Meowth: design (1.0.0, with the 1.1.0 additions at the end)

Binding contract: `docs/CONTRACT.md` / `docs/spec.json` (including the R30 "index core"
amendment). Review round 1 (`docs/REVIEW_round1.md`, decisions D1 to D11 in
`docs/STAGE3_DISPOSITIONS.md`) and review round 2 (`docs/REVIEW_round2.md`, decisions E1 to E12
and the behaviour failures H1 and H2 in `docs/STAGE3_DISPOSITIONS_round2.md`) and the remaining
findings of the final review (`docs/REVIEW_final.md`, K1, K3, K4) are implemented as described
below. This file says how the code meets them and lists what the Builder had to decide.
Where round 2 changed a round 1 design, the text below describes the current behaviour.

## Files

| File | Purpose |
|---|---|
| `meowth/__init__.py` | `__version__`. |
| `meowth/__main__.py` | argparse CLI: `status`, `rebalance`, `run`, `liquidate`, `orders`, `settle`, `doctor`, `open`, and `running` (used by `restart_meowth.bat`). `--home` (or `MEOWTH_HOME`) is required. |
| `meowth/util.py` | Env flags (`DRY_RUN`, `TRIUMVIRATE_SANDBOX`), UTC time, exact money conversion, atomic writes, the home folder's `.env` reader. |
| `meowth/config.py` | `Config`, `validate()`, `load_config()` (errors name the file), the default `config.toml`, `unreachable_settings()` (D10). |
| `meowth/strategy.py` | Pure rule: `momentum_trend_targets()` and `blend_with_core()`. |
| `meowth/ledger.py` | `Ledger`: append-only SQLite (WAL, synchronous=FULL, UPDATE/DELETE triggers), balances by replay, activity log, summaries, snapshots, benchmark lots, **the open-order book** (order events), `reverse_fill` (a compensating `reversal` entry), backup. |
| `meowth/risk.py` | `check_order()` (pure) and `check_liquidation()`. |
| `meowth/broker.py` | `PaperBroker`; strict answer parsers; `MarketData` (quotes and monthly bars, no account); `RobinhoodBroker` (review, place, reconcile by order id). |
| `meowth/approvals.py` | `ApprovalStore`. |
| `meowth/engine.py` | `Engine`: targets, plan, rebalance, liquidate, status, live gate, the single send gate `_send`, open-order reservations, books-versus-broker check and the NEEDS_ATTENTION state, approvals bound to one order, `month_settled()`, `settle_order()`, snapshots, cash sync. |
| `meowth/data.py` | `PriceBook`: the bundled `data/monthly_closes.csv` (never extended) and cached quotes. |
| `meowth/scheduler.py` | Pure calendar functions: trading days, holidays, early closes, the rebalance window, `rebalance_due`, `monthly_run_due`, `next_window`, `approval_good_until`. |
| `meowth/heartbeat.py` | `write_once()` and `start()`. |
| `meowth/dashboard.py` | `DashboardApp.handle()` (socket-free) and `DashboardServer` (127.0.0.1 only). |
| `meowth/static/` | `index.html`, `app.js`, `app.css`, vendored uPlot (unmodified). |
| `meowth/app.py` | Wiring for a home folder: paths, logging, `QuoteSource`, `HistorySource`, the doctor marker, `build_runtime()`. |
| `meowth/runner.py` | `python -m meowth run`: the home lock, heartbeat, dashboard, the tick loop, the month markers (`started`, `done`, `ended`, `reopened`), `carry_out()` and the request hand-over for one-off owner commands. |
| `meowth/backtest.py` | `python -m meowth.backtest` (offline, bundled data only; unchanged in this round). |
| `meowth/proposals.py` | JSON proposal files under `<home>/proposals`. |
| `meowth/discord_adapter.py` | Optional phone approvals (lazy `discord.py` import), reconnecting for as long as Meowth runs. |
| `meowth/mcp_client.py` | Optional connector to Robinhood's remote MCP server, reconnecting with bounded back-off. |
| `start_meowth.bat`, `restart_meowth.bat`, `open_dashboard.bat` | Windows helpers (CRLF). |
| `tests/unit/` | 334 unit tests. `conftest.py` holds `SlowRobinhood`, a fake broker whose orders do not fill in the same call. `test_round2_orders.py` and `test_round2_app.py` hold one or more tests per round 2 finding. |
| `tests/fixtures/` | Two real Robinhood answers (quotes, monthly bars) used by the parser tests. |

## Dependencies

- Run time: Python 3.11+ standard library, plus `tzdata`.
- Optional, imported lazily: `discord.py` (phone approvals), `mcp` (live trading and real prices in practice).
- Vendored: uPlot 1.6 (MIT). No pandas, numpy, requests or web framework. No AI model calls at run time.

## Design notes

**The model proposes, code executes.** The strategy is two pure functions. The engine turns
weights into orders and passes each one, with explicit facts, through `risk.check_order`. Nothing
writes `config.toml` after first creation; no endpoint or command changes a Config value.

**Money is exact; history is append-only.** Integer micro-dollars, decimal-string quantities,
triggers that abort UPDATE and DELETE on every ledger table.

**One open-order book (D1).** `ledger.update_order(ref, state, ...)` appends an event only when
something changed; the latest event per ref is the order's state, and `first_ts` is when it was
first sent. States: `sending` (engine, before the broker is asked), `uncertain` (live broker,
before the place call, or after an answer without an order id), `submitted` (acknowledged with an
order id), `not_found` (a complete look-up found no such ref: the same ref may be sent again),
and the terminal states `filled`, `closed`, `rejected`, `retry`, `error`, `sent`. While an order
is open it
- reserves its dollars: open buys are subtracted from the cash and added to the invested value
  given to `check_order`, on any calendar day;
- blocks a new order for the same fund and side, in rebalance and in liquidate;
- appears in `status()["open_orders"]` and on the dashboard.
A buy that `check_order` refuses but would allow once the unfinished sells complete gets the
status `waiting_for_sells`: nothing is logged as refused, and the monthly run places it (through
approvals and every limit) when the sells are done. With `PaperBroker` everything fills in the
same call, so the book is always empty and practice behaviour is unchanged.

**One send gate (E1).** `Engine._send` is the only place that calls `broker.submit`: first sends
and re-sends, from rebalance, from the loop and from liquidation. Immediately before the broker is
asked it checks market hours (live), then `risk.check_order` with fresh facts (STOP file, today's
order count, caps and cash with every other open buy reserved) and, for buys, the needs-attention
hold. A re-send leaves its own reservation out of the facts (it replaces it) but counts as an
order of the day it is sent (`ledger.order_refs_on` counts distinct references sent or sent again
that day). An owner liquidation is checked by `risk.check_liquidation` instead, as before.

**Reconcile by order id, never by guessing (D2, E2).** The place answer must carry an order id
(top level, under `data`, or in an `order` object there); it is stored and every later look-up is
`get_equity_orders(order_id=...)`. A look-up that fails, or shows nothing, leaves the order open.
An order without an id (the place call raised, or answered without one): `reconcile()` lists the
orders created since it was first sent (all pages) and accepts only an exact `ref_id` match. Only
a complete listing without such an order gives `not_found`; the engine then sends the SAME ref_id
and amount again, through `_send`, at most `MAX_RESENDS` = 2 times in total and at most once per
day. After that it is never sent again: `check_books` raises NEEDS_ATTENTION with the settle
command. If the review said `customer_approval_required`, the book entry is marked
`waiting_in_app`: it stays open and reserved, never becomes `not_found` and is never re-sent; the
owner is told to approve or decline it in the Robinhood app. It ends by a broker answer carrying
its id, or by the owner settling it (asked for as soon as the broker's share count for that fund
moves, or after a trading day). Matching by fund, side or time does not exist. A broker order id
can belong to one ref only.

**Owner commands for a stuck order (E4, K1).** `python -m meowth orders` lists every open book
entry (reference, fund, side, amount, state, first sent, order id if any, what it waits for).
`python -m meowth settle --ref <first 8 characters>` with `--cancelled` or
`--filled --quantity Q --price P [--fee F]` calls `Engine.settle_order`. Without `--yes` it only
prints a preview. With it, a fill is booked under its own id (`<ref>/settled-<n>`) or the entry is
closed, an activity line "Order settled by owner" is written, and `check_books` runs: if the books
still differ from the broker, NEEDS_ATTENTION stays. It goes through `carry_out`, so a running
Meowth carries it out (same hand-over as liquidate).
- *Neutral prompt.* `Engine.settle_command` gives both forms, assumes neither and never contains
  `--yes`; every place that shows it (NEEDS_ATTENTION text, page, `orders`, README) says "check
  the Robinhood app first" and "add --yes only after reading the preview".
- *Only when Meowth has stopped trying.* `open_orders()` marks an order `stuck` (and carries the
  command) only when its re-sends are used up, when `check_books` raised needs-attention for it,
  or when it has been open (also: waiting in the Robinhood app) for more than a trading day.
  Other unconfirmed orders are marked `still_checking` and the page says "Meowth is still
  checking this order".
- *Plausibility.* `--filled` is refused when quantity x price is more than 10% away from the
  order's amount; for an order in shares, when the shares differ by more than 1% or the price is
  more than 10% away from the last known price. `--force` overrides. The preview prints the
  comparison either way.
- *Undo.* `settle --ref <ref> --undo [--yes]` takes back the latest settlement of that order.
  For a settled fill, `Ledger.reverse_fill` appends a `reversal` entry that the replay applies as
  the exact opposite of the fill (cash, quantity, cost basis and realized profit), so every
  balance returns exactly to its earlier value; nothing is updated or deleted. It is refused when
  a later sale of that fund exists, or when the cash of a reversed sale has been spent. The order
  goes back into the open book in the state it had (`settled_from`), with an activity line
  "Settlement undone by owner", and can be settled again. Summaries subtract a reversal in the
  period it is made.
After the owner deletes NEEDS_ATTENTION while an order is still stuck, the same issue is logged
and sent again once per day.

**Books versus broker, and NEEDS_ATTENTION (D2, E10).** Before planning and after each live run
the engine reads `get_equity_positions` (every page, strict shape) and compares quantities with
the ledger (tolerance 0.0001 shares or 0.1%). A fund with an open order is "not yet known": it
neither counts as a difference nor as agreeing. A difference, an order still open after more than
one trading day (three for an order the broker does not hold and that may still be sent again:
the time its bounded re-sends need), or an unconfirmed order that cannot be sent again writes
`<home>/NEEDS_ATTENTION` (what differs and what to do), logs it, and tells the owner through the
notify hook (Discord). While the file exists no buy is sent for any fund; liquidation sells what
the BROKER reports. The file is removed only when every fund agrees and no order is in flight; if
the owner deletes it, the same difference is not raised again (fingerprint kept in the activity
log; stuck orders are repeated daily), and shares the broker reports still count toward the pot
cap. If the
positions cannot be read at all, buys are held for that run without raising the durable state.
Cash sync records a deposit or withdrawal only when no order is open, the books agree and no
attention file exists.

**Fail closed on every live answer (D3).** Parsers in `broker.py` read each field from the one
place it is expected (top level or directly under `data`) and raise `ShapeError` otherwise.
`review_verdict` is clean only for an `order_checks` key that is an empty list with no non-empty
`error`, `errors`, `warnings` or `alerts` beside it (E12); `customer_approval_required` is recorded
on the open order ("waiting in the Robinhood app"). Dollar orders below 1.00 USD are refused before any call. `doctor --broker` calls
only the seven read-only tools, prints PASS or FAIL per tool without account numbers or balances,
exits non-zero on any FAIL and writes `data/doctor_ok.json` (version stamped) only when all pass.

**Live gate (R27) and what the application adds (D3, D4).** `Engine.effective_mode()` is the three
R27 conditions (config mode, `LIVE_OK`, `agentic_allowed` for the exact account), which is what
the locked tests exercise. The application (`app._live_start`) additionally needs a passed doctor
marker for this version, the account setting and a working connection. Practice and live use
separate files; the live files are created only after every condition has passed.
A home whose config says live never trades the practice book: if live is not active the engine
gets `trading_paused_reason` and sends nothing at all; `rebalance` and `liquidate --yes` say why
and exit 1. A live ledger is always reported as `mode: "live"`, with `live_paused: true` and the
reason when it may not trade, so real positions are never labelled practice. (The bare `Engine`
keeps `paper_fallback=True` as its default because that is the behaviour the locked R27 tests
pin; the application always passes `False` for a live-configured home.)

**One trading process per home (D4, E9).** `run`, `rebalance`, `liquidate --yes` and `settle` use
the same OS lock. When `run` holds it, the one-off command writes a request file
`data/requests/<32 hex characters>.json` (command, asked-at time, how long it waits), the loop
carries it out through the same `carry_out()` function and writes the answer; a request not
answered in 90 seconds is withdrawn (also when the command is interrupted). The loop removes every
request file it sees and carries one out only when its file name matches that pattern, the command
is a known one, and its asked-at time is neither in the future nor older than the caller's wait
(at most 2 minutes). The answer file is named after the request FILE, never after anything inside
it. The folder is emptied at start-up. Real orders are only sent while `scheduler.market_is_open`
(the application gives the engine a `market_open` hook; `carry_out` refuses a live rebalance
outside hours). Practice mode is exempt.

**Approvals bind one order (D5, E8, H1, H2).** An approval matches an order only for the same
fund and side and an amount within 2% or 1 USD (share quantity within 2% for full exits). An
approved approval is good until the close of the next trading window that begins after it was
given (`scheduler.approval_good_until`), so a yes given in the evening is used the next morning.
After that, or when the order no longer matches, it is void: consumed unused with an activity
line (`void: true`), and a new request is made. Only the engine's own successful `consume()`
releases an order; an approval that is already consumed (voided, or used up by anyone else) is
never read as "sent" and releases nothing. While the STOP file exists, approved buy approvals are
voided (in `rebalance` and by a loop step), so Resume revives none. Requests are created at the
`now` the engine was given, and every approval read inside the engine uses that clock.
The page, the Discord message and the command line say until when a yes given now is good, each
in the PC's own time zone (Discord with the zone's name)
(`status()["approval_window"]`); after Approve the page says when the order goes out. A pending
request whose amount no longer matches is replaced. A denial holds for the month.

**The monthly run converges and catches up (D6, E3).** `Loop.monthly` runs inside the window on
any trading day while the month is not finished. An attempt is made at most every 60 seconds
(every 5 minutes when the last one changed nothing; at once when the owner approves something).
"Done" is decided by one test, `Engine.month_settled()`: a fresh plan from a usable price history
and readable books is empty (an order the owner denied this month counts as decided), no order is
open, and no approval for a planned order is pending or approved and unused. Requests and
approvals left over for orders that are no longer planned are withdrawn or voided with an activity
line at that point. An attempt that did nothing is never "done": `Engine.rebalance` sets
`Engine.last_skip` (why it was skipped, or None when it ran), and orders rejected by the review,
refused by a limit or cancelled at the broker stay in the plan and are tried again on the next
trading day. Progress and waiting reasons are written once per wording, shown on the dashboard
(`status()["notices"]`) and sent to Discord; a month that ends unfinished, or passed without
Meowth running, is reported once.

**Fewer broker reads while a month is stuck (K4).** `Engine.rebalance` compares the books again
after its run only when something may have gone out (not when every planned order was refused),
and the loop then calls `month_settled(books_fresh=True)`, which reuses that comparison instead
of reading the positions again. When an attempt ends with every planned order refused by a limit
or by needs-attention, the loop is in a slow state: the next attempt is 30 minutes later (at once
when the owner approves something, hands in a command, or the attention file appears or goes),
that attempt also does the cash sync from the same comparison, and the separate five-minute sync
is skipped. In that state the broker's positions are read once per 30 minutes.

**An owner liquidation ends the month (E6).** The month's state lives in `rebalance` activity
rows: `started`, `done`, `ended`, `reopened`. After a liquidation that sold something,
`runner.end_month` writes `ended`: the command-line path (`carry_out`) calls it directly, and the
loop calls it when it finds, in a tick step that runs before the command-line requests, a
liquidation sell in the ledger that it has not accounted for (so the dashboard, or any other way
of calling `Engine.liquidate` in the running process, cannot be missed, and a `rebalance` asked
for afterwards reopens the month). In an ended month the loop makes no
further attempt, shows a notice saying so and how to start again, and voids any approval given
afterwards. `python -m meowth
rebalance` (a real one, not `--dry-run`) on a `done` or `ended` month writes `reopened`; the loop
then carries the month to `done` again, which is also how an approved request from a manual
rebalance gets carried out. `Engine.liquidate` itself is unchanged. The monthly attempt checks
"ended" once more at the last moment, inside `Engine.trading()` (the lock a liquidation takes)
and holds that lock for the whole attempt (K3): a liquidation that landed since the tick began is
seen there and the attempt is dropped; one that arrives during the attempt waits and sells after
it. A liquidation is therefore never followed by a buy of the same run.

**Honest prices (D7).** Without a connection, practice mode uses the frozen bundled sample and
says so (`status()["prices_info"]`, the page, `status`, the README), with a warning once it is
older than last month. With `MEOWTH_BROKER_QUOTES=1` practice reads real quotes and monthly bars
through `MarketData` (no account tool). With a connection the signal uses one consistent series
from `get_equity_historicals(interval="month")`: the 13 completed months through last month.
These closes are split-adjusted but not dividend-adjusted, so bond and property funds score
slightly lower live than in the backtest. The bundled file is never extended. Live mode falls
back to it only while it still reaches last month, with a visible warning; otherwise nothing is
traded. History requests are limited to one per 10 minutes and 12 per day.

**The history must be whole, and one source per month (E5).** `HistorySource.closes()` raises when
any fund on the allow-list lacks one of the 13 months in the source in use; the message names the
fund and the missing month. The engine then plans nothing (no sells either), the loop writes one
waiting line and shows it. A broker history with a gap is never replaced by the bundled file.
`Runtime.rebalance()` (the application's wrapper around `Engine.rebalance`) calls
`HistorySource.pin()` once an order of the month has been requested; the source (`broker` or
`bundled`) is written to the activity log (kind `prices`) and is used for the rest of that month,
also after a restart. (The pin is made by the Runtime wrapper, which the loop and the commands
use; code that calls `Engine.rebalance` directly does not pin.) The strategy function itself is unchanged.

**Dashboard.** Unchanged security model (token, Host, Origin, JSON, GET never writes, two-step
liquidation). The confirm answer now carries `ok`, `failed`, `open` and a message, and the page
reports a refused or failed liquidation as failed. New on the page: open orders, the attention
banner, "LIVE, PAUSED" and "not trading" states, the price-source line, settings notes, monthly
progress notes and "phone approvals offline".

**Start-up, messages and scripts (D9, O1, E7, E11).** A start-up failure is logged with its
traceback and printed as one sentence naming the file to fix; tracebacks go to the log file only
(the console formatter drops them, and one-off commands install a null handler so Python's
last-resort handler prints nothing). Every `load_config` error starts with the file name and names
the setting that is wrong. `status` on a healthy live home says "live (this command shows the
saved books and does not contact Robinhood)". `start_meowth.bat` keeps the window open on any
failure and names the next file to double-click. The `.bat` files look for the code folder named
in `CURRENT` next to the home folder first, then inside it, and use that folder's `.venv`.
`restart_meowth.bat` asks `python -m meowth running` whether a Meowth holds the home lock (exit
code 0) or not (1; a left-over `meowth.pid` is removed): when none does it starts normally, also
after a crash; when one does it asks it to stop, waits, asks again, and never starts a second
copy or kills a process. A stopping Meowth removes `meowth.pid` last, after it has released the
home lock, so the script never starts the next copy too early. `running` also says when the lock is held but `health.json` is older
than 3 minutes (a stuck process the owner has to end). The running process logs to `meowth.log`,
one-off commands to `cli.log`. A DEBUG level applies to Meowth's own loggers only.

**Backtest result (bundled data, default settings; unchanged):** cagr 0.1155, max_drawdown
-0.1700, sharpe 0.840, benchmark_cagr 0.1069, 273 months, final_value 12.03.

## Not verified in this build

- `meowth/mcp_client.py` (connection, OAuth sign-in, reconnect loop) was never run against
  Robinhood's server: the build environment has no network and no credentials.
- Quotes and monthly bars are parsed against two real sample answers. The shapes of the review,
  place, order-list, account, portfolio and position answers follow the published tool
  descriptions; where exactly `order_checks`, `customer_approval_required`, `buying_power` and the
  account list sit inside `data` is not confirmed. The parsers accept the top level or `data` and
  refuse anything else, and `doctor --broker` checks the read-only ones on the owner's PC. The
  review and place shapes cannot be checked without placing an order; if they differ, live orders
  are rejected or stay "uncertain" and nothing is assumed.
- What a place answer looks like when Robinhood's own in-app approval is on is unknown. If it
  carries no order id, the order stays `uncertain` and "waiting in the Robinhood app", is never
  re-sent, and leads to NEEDS_ATTENTION when the shares move or after a trading day.
- That Robinhood de-duplicates a repeated place call by `ref_id`, and for how long, is unknown.
  A re-send only follows a complete order listing without that reference and is bounded to two.
- The README section "First live run: shake-down checklist" lists these items and what the owner
  sees for each. Live mode in 1.0.0 is for a supervised first run.
- `meowth/discord_adapter.py` was checked by import against discord.py 2.7 only.
- The `.bat` files were not executed (no Windows here); `icacls` hardening of `mcp_auth.json` is untested.
- The page was rendered in headless Chrome, not in the owner's browser.

## Builder assumptions (what the contract and the dispositions did not settle)

Ledger
1. Buy fees are part of the cost basis; a sell realizes proceeds minus its fee minus the removed basis.
2. `external_id` is unique per entry kind; dry-run fills have their own id space.
3. Every `record_*` also writes an activity row (kinds `deposit`, `withdrawal`, `fill`, `dividend`).
4. `summary()` bounds are inclusive; a date-only `end` covers that whole day; dry-run fills are left out.
5. `activity(since=...)` is inclusive; newest timestamp first, then newest insertion.
6. Amounts must be above zero; a withdrawal above the cash raises ValueError; timestamps must parse as ISO-8601.
7. A sell within 1e-9 shares of the holding sells the whole holding.

Config and risk
8. `validate()` also rejects duplicate symbols, the name `CASH`, non-integer counts, and an empty or `CASH` core symbol even at weight 0. It does not reject settings that merely cannot be carried out together; `unreachable_settings()` reports those.
9. Refusal reason names the first failing rule in this order: side, notional, allow-list, STOP, daily count, per-order cap, pot cap, cash.
10. The daily order count applies to sells too, but liquidation is exempt from it.
11. Non-finite facts or limits passed to `check_order` are refused.

Engine
12. Dry-run follows `dry_run=True` or `DRY_RUN=1` only; it creates no approvals and no book entries and logs every planned order.
13. `status()["pending_approvals"]` is a list that also equals its count; `positions` equals `Ledger.positions()`. Extra keys: `mode_reason`, `live_paused`, `trading_paused`, `dry_run`, `prices`, `prices_missing`, `core_symbol`, `core_weight`, `open_orders` (each with `waiting_for`, `stuck`, `resends`, `settle_command`), `reserved_usd`, `needs_attention`, `attention`, `config_warnings`, and from the application `prices_info`, `notices`, `phone_approvals`, `version`, `approval_window`.
14. Plan amounts are not rounded; a buy overshooting cash or the pot cap by at most 2% (at least one cent) is trimmed, more is refused.
15. A position whose target weight is zero is sold by share quantity; other orders by dollar amount.
16. The reference for a new order is derived from (date, symbol, side) as the contract says; an unresolved order keeps its own reference whatever the date.
17. An approval's validity is counted from its decision time (the request time if there is none) to the close of the next trading window that begins after it. A yes given inside a window is therefore good for the rest of that window and all of the next one.
18. A denial by the owner holds for the calendar month; a request replaced by Meowth itself is not a denial.
19. A broker review refusal ends that order for the day (a new reference the next day).
20. A broker exception other than ValueError from a broker that cannot reconcile ends that order for the day.
21. Open sells do not free cash or pot room until they are filled.
22. Any open order older than one trading day (not only uncertain ones) raises NEEDS_ATTENTION; a `not_found` order without an order id that still has re-sends left does so from the third trading day after it was first sent. An order counts as "stuck" on the page and in `orders` when it is `uncertain`, `not_found` or that old.
23. In live mode the pot-cap check uses, per fund, the larger of the ledger's and the broker's last reported quantity.
24. Liquidation in live mode sells the quantities the broker reports when they can be read, else the ledger's.
25. Refusal and waiting lines are written once per order and wording per process, not once per attempt.

Brokers
26. `PaperBroker`: 9-decimal shares; a notional sell within one cent of the position sells all; optional `ts`.
27. `RobinhoodBroker`: `submitted` unless the answer already says filled; a failing review call is `rejected`; a non-UUID `ref_id` maps to a stable UUID; dollars floored to cents, shares to 6 decimals; fills are read only from `cumulative_quantity` and `average_price`.
28. A review answer with an empty `order_checks` but a non-empty `error`, `errors`, `warnings` or `alerts` beside it (any type: text, list or object) is not clean.
29. The account list is accepted under `accounts` or `results`; positions under `positions` or `results`; orders under `orders`; quotes and bars under `results`; the page cursor under `next` (at most 10 pages).
30. A cancelled or failed order that filled in part records the executed part and is `closed`.

Application, dashboard and CLI
31. A live-configured home that cannot trade live trades nothing (no practice trading either) and shows its live books when it has them, else its practice books.
32. The doctor marker is removed at the start of every `doctor --broker` run and is tied to the version, not to the account number.
33. `/api/activity` and `/api/approvals` return bare lists; `/api/liquidate` needs the `symbol` key; the confirm answer is HTTP 200 with `ok: false` when a sale was refused.
34. The dashboard port comes from `MEOWTH_DASHBOARD_PORT` or `--port` (default 8787); only the default may fall back to a free port.
35. `--dry-run` sets `DRY_RUN=1` for the process; safety flags in the home `.env` can only switch on; the `.env` is not read under `TRIUMVIRATE_SANDBOX`.
36. `status`, `rebalance --dry-run` and `liquidate` without `--yes` never connect and never take the lock.
37. A one-off owner command waits 90 seconds for the running process, then withdraws its request and exits 1. The running process judges a request's age by the PC's real clock.
38. `open` prints the plain address; the key is only passed to the browser, or printed with `--show-link`.

Scheduling and data
39. Trading days and early closes are computed by rule (regular holidays; 13:00 closes on 3 July, the day after Thanksgiving and 24 December when they are trading days). The window ends at 12:30 on those days.
40. Heartbeat every 30 seconds; one snapshot per UTC day, retried every 10 minutes until a price is available; one backup per day.
41. The practice deposit is made once and only for a practice-configured home.
42. The signal is given exactly the 13 completed months through last month per fund; a fund missing any of them stops the whole rebalance for that try (E5). The check covers every allow-listed fund, held or not.
43. "No rebalance happened last month" is reported only when Meowth's activity log already existed before that month began.
44. In live mode cash dividends arrive as deposits (not income) until a dividend feed is added.
45. Home-folder files beyond the brief: `data/meowth.lock`, `meowth.pid`, `dashboard.json`, `dashboard.token`, `quotes.json`, `mcp_auth.json`, `doctor_ok.json`, `requests/`, `ledger_live.db`, `approvals_live.db`, `discord_posted.json`; `backups/`; `logs/cli.log`; `NEEDS_ATTENTION`; a `SHUTDOWN` request file.

Round 2 (what E1 to E12, H1 and H2 did not settle)
48. Re-sends: the first re-send may happen on the day of the first send (after a successful look-up); "at most one per trading day" is counted per re-send, by the UTC date of the engine's clock, which is the same for all of a trading session. A re-send is a buy like any other: while NEEDS_ATTENTION exists it is held, and since attention is not cleared while an order is open, the owner then has to settle that order.
49. Month test: an order the owner denied this month is decided and does not keep the month open. An order refused by a limit, rejected by the review or cancelled at the broker does keep it open (it is tried again; the notice says why).
50. When the plan is empty and nothing is open, requests still pending for this month are withdrawn (decided by `meowth: no longer needed`) and unused approvals are voided, each with an activity line, so the month can finish.
51. `settle --ref` needs at least 6 characters and must match exactly one open order. It also works without a connection (no running Meowth, live home): the entry is recorded and the books are compared the next time Meowth is connected.
52. `settle --filled` books the owner's numbers as a normal fill; `--cancelled` covers cancelled, rejected and never placed. With dry-run on, `settle --yes` and `settle --undo --yes` record nothing and say so.
53. A liquidation "sold something" when any result is filled, submitted, open, uncertain, sent or closed; a refused, failed or dry-run liquidation does not end the month.
54. Only a real `rebalance` command reopens a month; Resume, a restart or `rebalance --dry-run` do not. In an ended month every unused approval (buy or sell) is voided with an activity line.
55. The price source is pinned in practice mode too, and the pin is read back from the newest 50 `prices` activity rows.
56. `status()["pending_approvals"]` and the dashboard read approvals at the real clock; only the engine's own decisions use the `now` it was given.
57. `running` treats the home lock as the test for "alive"; the heartbeat age only changes the wording. Its exit codes: 0 a Meowth holds the home, 1 none does, 2 no home given.
58. New activity kinds: `settle`, `prices`, `request` (also for ignored requests); `rebalance` rows carry `status` `started`, `working`, `waiting`, `done`, `ended`, `reopened` or `unfinished`.
59. New home-folder behaviour: request files carry `asked` and `wait`; `start_meowth.bat` and `restart_meowth.bat` end every dead end with a "Next step" line.

Final review (what K1, K3 and K4 did not settle)
60. Plausibility for an order in shares uses the latest quote Meowth has; without one, the price the order was sized with. A dollar order whose amount is unknown never fits (it needs `--force`).
61. A settled fill has its own ledger id, not the order's reference, so that after an undo the broker's own fill for that order can still be booked.
62. Undo is refused when ANY later sale of that fund is in the ledger (not only a sale of those very shares), and for a reversed sale when the ledger's cash is lower than what that sale brought in. Later buys do not block it: the reversal is still exact.
63. After an undo the order keeps its re-send count and first-sent time, so an order that was stuck is stuck again at once. Daily snapshots written between a wrong settlement and its undo are not rewritten (the charts keep that day's point).
64. The slow state is: the attempt did not finish and every planned order was refused with no retry-later reason (a limit or setting) or because of needs-attention, or nothing was planned while needs-attention is raised. Stop, the daily limit and market hours keep the normal pace.
65. `status()["open_orders"]` entries carry `stuck`, `still_checking` and `settle_command` (empty unless `stuck`).

Backtest and proposals
46. Backtest: first decision at the 13th month-end; weights drift within the month; cost on start-of-month value; Sharpe with the sample deviation; numbers only in the report.
47. A proposal needs 120 daily snapshots and equity more than 5% under the benchmark; it suggests +0.25 `core_weight`, or, when the caps would refuse that, only the `max_order_usd` needed.

## 1.1.0: fleet member (chat, certification, fleet metrics)

Binding contract: `docs/CONTRACT.md` / `docs/spec.json` version 1.1.0 (R31 to R48 and the new
interface, data-handling, failure-handling and conditions-of-use entries). Everything in the
1.0 sections above still holds; trading, approvals, caps and the dashboard are unchanged. The
chat model never trades: it only produces text, and code decides whether that text is posted.

### New and changed files

| File | Purpose |
|---|---|
| `meowth/persona.py` | The voice and its guard: `FORBIDDEN_PHRASES` (a plain blocklist), `ALLOWED_FACTS`, `money()`, `chat_facts()` and its line helpers, `say()` (two or three original variants per kind), `guard_reply()`, `system_prompt()`, `fit_lines()` (the "(more on the dashboard)" rule), `command_reply()`, `notice()`, `safe_line()`. Pure; no I/O. |
| `meowth/llm.py` | `ChatResult`, `ChatError`, `AnthropicChat` (one POST to the Messages API over `urllib`, bounded retries, no tools, key hidden, `pop_unrecorded_estimate()` for tries that may have been billed), `UsageMeter` (monthly money cap, daily call limit, `add_cost()`, fail-closed spending file) and `usage_snapshot()` (read-only view for `doctor`). |
| `meowth/certify.py` | Claudia's certification requests: `parse_request`, `build_prompt` (proposal in a marked data block), `parse_verdict`, `answer_line`. Pure. |
| `meowth/commands.py` | `COMMAND_WORDS_MEOWTH` and `CommandHandler` (the owner's typed `!commands`; the only path to stop/resume from chat). |
| `meowth/fleet.py` | `IncomingMessage`, `Outgoing`, `SAFETY_WORDS`, `FleetBrain`: all conversation logic, synchronous, no Discord and no network code. |
| `meowth/roundtable.py` | The fleet's shared file, revision 2, byte-identical (sha256 `aa0bd190...a5a3`). Never edited; FleetBrain adapts to it. |
| `meowth/config.py` | Five chat settings with their validation and defaults. |
| `meowth/app.py` | `append_fleet_metric()`, `fleet_metric_on_day()`, chat paths on `HomePaths` (`chat_usage`, `chat_state`, `roundtable_state`, `fleet_metrics`, `discord_intents`), `Runtime.chat_status()` (the STATUS dict), `Runtime.press_stop()` / `press_resume()` (the STOP file, as the dashboard), `window_text()`. |
| `meowth/discord_adapter.py` | `allowed_mentions_for()` (importable without discord.py); message events for #meowth and #break_room; one worker thread for every FleetBrain call (the owner's typed commands and safety words first, stale chat messages dropped, Claudia's never); the intent fallback; persona lines on approval posts, decided posts and notices. |
| `meowth/runner.py` | `build_fleet()` (meter, model only with a key, wrapped in `MeteredModel`, roundtable, FleetBrain), `Loop.fleet_metrics()` (`equity_usd` once per UTC day), `record_rebalance_runtime()` (after every rebalance in `Loop._attempt` and `carry_out`). |
| `meowth/__main__.py` | `open` exits 1 and cleans up when no Meowth holds the lock; `doctor` chat lines (`chat_off_reason()`); `rebalance --dry-run` writes `rebalance_runtime_s`. |
| `meowth/util.py`, `meowth/heartbeat.py` | `replace_with_retry()` (PermissionError retried 5 times, 50 ms apart) used by every atomic write; `read_bytes_with_retry()` / `read_text_with_retry()` and `copy_aside()` (a damaged file's copy to `.bad`); the heartbeat logs instead of raising. |

### Threading

- `FleetBrain` is synchronous and holds its own lock. The Discord adapter never calls it on the
  discord.py event loop: every call (`startup`, `on_message`, `tick`, `learn_my_bot_id`) is handed
  to one dedicated daemon worker thread (`_Worker`: two queues, awaited with `asyncio.wrap_future`),
  one call at a time. The owner's typed `!commands` (his own message holding one of Meowth's
  command words, `CommandHandler.find_command`) and his messages whose first word
  (`fleet.first_word`, R33's skipping rules) is in `SAFETY_WORDS` go ahead of every queued normal
  call, so a plain "stop" or "sell" gets its how_to pointer at once; otherwise calls run in
  arrival order. Any other queued chat message that has waited more than 120 seconds
  (`STALE_SECONDS`, measured on the monotonic clock from the moment it was queued) is dropped
  without calling FleetBrain, so no model call and no late reply, except messages from
  `claudia_bot_id` (read from the FleetBrain), which are never dropped because certification has
  its own limits (R36) and a lost request would only expire after 48 hours; `startup`,
  `learn_my_bot_id` and `tick` are never dropped. A call already running is never interrupted.
  A slow model call (up to about 45 seconds) therefore
  cannot stall the gateway heartbeat or the Approve/Deny buttons, which are answered on the event
  loop at once. A daemon thread (rather than `asyncio.to_thread`, whose default executor has many
  threads) keeps "one worker thread" literal and never delays process exit.
- `tick()` is started about once a minute by the adapter's poster loop as its own task (through the
  worker), so a slow daily message never holds up the approval posts.
- The main loop thread keeps trading; `FleetBrain` reads `Runtime.chat_status()` (the same
  thread-safe ledger and approvals reads the dashboard thread uses) and `!stop` / `!resume`
  only create or remove the STOP file, exactly like the dashboard buttons.

### State files (all inside the home folder)

| Path | Written by | Contents |
|---|---|---|
| `data/chat_usage.json` | `UsageMeter` | `month`, `spent_usd`, `day`, `calls`, `damaged_month`. Atomic (temp file + `os.replace`). |
| `data/chat_usage.json.bad` | `UsageMeter` | A copy of a damaged spending file. |
| `data/chat/fleet_state.json` | `FleetBrain` | `turns` (last 10 #meowth turns, at most 3500 characters), `paused_day`, `cert_day`, `cert_calls`, `cert_ids`, `cert_blocked_day`. Atomic. A damaged one is copied to `fleet_state.json.bad`. |
| `data/roundtable/` | the shared roundtable | Its own state and channel log (revision 2 decides their format). |
| `data/discord_intents.json` | Discord adapter | Written when Discord refuses the Message Content Intent, so `doctor` can say so; removed after a connection with the intent. |
| `logs/fleet_metrics.jsonl` | `append_fleet_metric` | One `{"ts","metric","value"}` line per write (`utf-8`, `newline="\n"`). |

### Cost control (enforced in code, never in the prompt)

1. No key, no model: `AnthropicChat` is built only when `ANTHROPIC_API_KEY` is set, with
   `timeout_s=20, max_retries=1` and `max_tokens` 600 (worst case about 1 cent a call at the
   default prices).
2. `UsageMeter.allow()` is checked before every model call: the month's spend must be below
   `chat_monthly_cap_usd` (0 switches chat off) and fewer than `chat_max_calls_per_day` calls
   (0 switches chat off) may have been recorded today (UTC). Every call is recorded, failed calls
   as `record(0, 0)`, so a failing API still uses up the day's calls.
   Tries that may have been billed although no usage came back (a transport exception after the
   request was handed to the transport, or HTTP 500/502/503/504; 408, 429 and 529 are refusals)
   add a worst-case estimate: `AnthropicChat.pop_unrecorded_estimate()` gives
   (ceil(len(body_bytes) / 3), max_tokens) per such try, and the runner's model callable
   (`runner.MeteredModel`) pops it after every `generate()`, returned or raised, and adds a
   non-zero estimate with `UsageMeter.add_cost()` (cost without a call). So an API slowdown cannot
   spend past the cap unseen.
3. Unnamed #break_room messages may use the model only while `calls_today() < max * 2 // 3`; the
   last third is kept for the owner's direct questions, peers, the daily start and Claudia.
4. At most 5 certification calls per UTC day, counted (and the proposal id stored) before the
   call, so a crash or a failure never leads to a second call for the same id.
5. A damaged spending file (not UTF-8, e.g. re-saved as UTF-16; not JSON; not the meter's shape)
   fails closed: its bytes are copied to `.bad` (best effort), then one atomic replace puts a file
   recording the month at the cap in its place, and chat stays off until the next UTC month, also
   after a restart. If that replace fails (disk full, a lock) or the process dies before it, the
   damaged file is still there, so a restart is still at the cap (never "no file = empty month").
   A file that cannot be written keeps the totals in memory; the next `record()` tries again.
6. Because the cost of a call is known only after it returns, the month can end above the cap by
   at most one call (its estimate included).
7. As a backstop outside Meowth, the owner guide tells the owner he can set a monthly spend limit
   for the key's workspace in the Anthropic Console.

### Safety of model text

- The model gets `system_prompt(facts)` (persona, rules, forbidden phrases and the 17 allowed
  facts only) and a message list; it is never given tools. FleetBrain never passes model text to
  `CommandHandler`, the approval store, the engine or the config.
- `!stop` / `!resume` run only from the owner's own typed command (`CommandHandler.find_command`
  on his #meowth message, or a roundtable `command` decision for his #break_room message, checked
  again against `owner_id`). A first word such as "stop" or "approve" gets the `how_to` text
  instead of a model call.
- Every model text passes `guard_reply` before it is posted: forbidden phrases, `@everyone`,
  `@here`, role mentions, key- or token-like strings and the certification pattern are refused;
  every dollar amount must be one of the facts' amounts, and in practice mode it must say practice
  or pretend. The text is cut at whitespace (1500 characters in #meowth, 1900 in #break_room, 300
  for a certification reason) and checked again after the cut.
- Only `certify.answer_line` output ever contains a certification verdict.
- Every post carries `AllowedMentions` from `allowed_mentions_for(out)`: no everyone/roles, no
  reply ping, and only the one peer bot for a peer reply or the daily start.

### Failure handling

- Any exception from `status()`, `chat_facts()`, the model or the meter is caught: in #meowth the
  owner gets `persona.say('chat_paused')` at most once per UTC day; in #break_room, for the daily
  start and for certification nothing is posted. FleetBrain never raises.
- A damaged FleetBrain state file (not UTF-8, not JSON, wrong shape) is copied to `.bad` and then
  replaced atomically by a fresh state; the #meowth turns start empty and no certification is
  answered for the rest of that UTC day (also after a restart, and also when the replace failed,
  because the damaged file then stays). A file error is logged and never raised.
- A state file that exists but cannot be read (an OSError such as a virus-scanner lock beyond the
  retries) is never overwritten: `_save()` writes nothing while it is unread, and the read is
  tried again (at most once a minute, and at once for a certification request). Until it can be
  read no certification request is answered; when it can, its ids and counts are used and the
  #meowth turns kept meanwhile are added to its turns.
- Certification ids must be stored durably before the model call: `_save()` returns whether the
  state was written, and when it was not, the id and the call count are rolled back and no model
  call is made (fail closed).
- Discord refusing the Message Content Intent (`PrivilegedIntentsRequired`): the adapter logs the
  fix (turn on Message Content Intent for Meowth's bot in the Discord Developer Portal), writes
  `data/discord_intents.json` and reconnects with the 1.0 intents, so approval buttons keep
  working with chat off.
- With DRY_RUN / TRIUMVIRATE_SANDBOX set the Discord adapter sends nothing and `AnthropicChat`
  without an injected transport raises `ChatError('dry run')`; nothing else changes.

### Fleet metrics

- `equity_usd`: the running process writes one line within seconds of starting when the current
  UTC day has none in `logs/fleet_metrics.jsonl` (the file is read once per UTC day), then one per
  UTC day.
- `rebalance_runtime_s`: one line after every `engine.rebalance` run carried out by
  `python -m meowth run` (each monthly attempt and each handed-over `rebalance` request) or by
  `python -m meowth rebalance` (with or without `--dry-run`).
- `chat_reply_seconds`: FleetBrain's metric callback after every model call that returns.

### The voice

The persona is an original character: a street-smart, fast-talking New York trading-floor cat
who calls the owner "boss", likes cash, uses light cat and money puns and keeps a veteran
trader's discipline. Every line is written for Meowth; none quotes or imitates any show. Each
`say()` kind and each command reply has two or three short variants. Numbers, symbols,
practice/live and deadlines always come from the facts, verbatim; the dashboard keeps its plain
wording. `FORBIDDEN_PHRASES` is the contract's list as plain data, used only as a blocklist (and
listed to the model as phrases it must never use).

### Builder assumptions for 1.1.0 (what the contract did not settle)

Chat routing
1. Only model replies to the owner (#meowth, and owner answers in #break_room) are posted as replies. Command answers, the how_to text, chat_paused, peer replies, the daily message and certification answers are plain posts.
2. A roundtable `command` decision is carried out only when the author is the owner (checked again in FleetBrain); `handle()` gets `decision.command` (the `!command ...` text).
3. The first word: whitespace-separated tokens; any number of leading Discord mentions (`<@id>`, `<@!id>`, `<@&id>`, `<#id>`), the name once (`meowth` with an optional `,` or `:`), one greeting word (punctuation ignored), in any order; the first remaining token with every non-letter/digit character removed. "hey hi stop" therefore goes to the model ("hi").
4. An owner message that is empty after its leading mentions gets nothing (no model call).
5. `find_command` needs no space before `!` ("hey!stop" counts).
6. `tick()` checks the model, the meter and `allow()` before `start_due()`, so `status()` is not read every minute and `record_start()` is only called when chat is available.

Persona and guard
7. `guard_reply` checks the stripped text, cuts it (at any Unicode whitespace), then checks the cut text again, because a cut can drop the word practice next to an amount.
8. `say()` checks the whole fact line (key and value). On overflow `say('up')` keeps the plain line `Meowth v<version> up` (its flavour suffix is dropped with the flavour).
9. `chat_facts` raises ValueError for a mode other than practice/live and for a non-finite amount (chat is then unavailable); line breaks inside text values become spaces.
10. Command replies: one flavour line, then item lines; `!status` also shows the prices source and the next rebalance. An unreadable status gives a plain "can't read the books" reply; a failing stop()/resume() says so and points to the dashboard button. Item lines are made safe (no mass mention, no forbidden phrase) instead of raising.

Model and meter
11. `AnthropicChat` error messages carry only the HTTP status and the error type (the key is redacted if ever echoed); a transport answer that is not a (status, dict) pair counts as a transport failure; negative or non-numeric usage counts are read as 0.
12. A spending file that exists but cannot be read after the retries (an OSError) keeps chat off (allow() False, spend = cap) and is read again at most once a minute; calls and `add_cost()` amounts recorded meanwhile are added when it can be read. It is not copied or replaced (it may be fine), and `doctor` says it "cannot be read right now" (`usage_snapshot()` returns `unreadable` True) instead of calling it damaged. Bytes that are not UTF-8 count as damaged, as does JSON nested too deeply to parse (RecursionError).
13. A damaged month stays at the cap even when the owner raises the cap (`damaged_month`, spend = max(cap, recorded)).

FleetBrain state
14. One file, `data/chat/fleet_state.json`. A damaged file is copied to `.bad` and replaced at once by a fresh file with `cert_blocked_day` = today, so a restart the same day stays closed (if the replace fails, the damaged file stays and gives the same result). A file that exists but cannot be read is left untouched and blocks certification until it can be read (see Failure handling). The last 1000 proposal ids are kept.
15. Proposal ids are compared exactly; author and target are compared to "meowth" after strip, in any case.
16. `my_bot_id` comes from AGENT_PEERS' Meowth entry; without one, the adapter fills it in from Discord's own bot id at connect (`learn_my_bot_id`), so certification works without the roundtable.

Wiring
17. The runner builds FleetBrain whenever MEOWTH_OWNER_USER_ID and MEOWTH_DISCORD_CHANNEL_ID are set, also without a key (typed commands work with chat off). A failure while building the chat parts is logged and Meowth runs without chat. The roundtable is built only with AGENTS_CHANNEL_ID and a Meowth entry in AGENT_PEERS.
18. The adapter asks for the chat intents only when a FleetBrain exists. After PrivilegedIntentsRequired it uses the 1.0 intents for the rest of the process (restart after turning the intent on).
19. Engine and runner notices sent to Discord get a persona line (`needs_attention` for attention notices); after a button press `say('approved')` or `say('denied')` follows the approval's current status (none for an expired one).
20. `chat_status()`: `expires_at` as "Wed 12 Nov 10:00 UTC"; an order in shares gets shares times the last price as its amount; `next_rebalance` is the window open now or the next one while the month is unfinished, else next month's first trading window; `prices_source` is a short phrase.
21. `equity_usd`: on its first tick of each UTC day the loop reads `logs/fleet_metrics.jsonl` once; if the file cannot be read (OSError) it assumes the line exists (no duplicate). Bytes that are not UTF-8 are decoded with replacement characters and only spoil their own lines: every line that still parses as one JSON object counts (stray NUL, BOM and replacement characters around a line are ignored), so a re-saved or torn file never stops the daily line. Values are rounded to cents; `rebalance_runtime_s` to milliseconds. `carry_out` writes `rebalance_runtime_s` only when the rebalance really ran (not when it refused first).
22. `open` treats a missing lock file as "not running" (and creates none). `doctor` with a broken config.toml uses the default chat settings for its chat lines; a damaged spending file is reported, never renamed by `doctor`.
23. New homes get the five chat keys in their first config.toml; existing config.toml files keep working with the defaults.

Review round 1 (remediation)
24. The system prompt forbids only the word certify and allows the one 'YES: <reason>' / 'NO: <reason>' line only for Claudia's certification request (the message with the `<<<PROPOSAL` block), answered with exactly that line; it forbids a YES/NO verdict on anything else, so peer text or the owner cannot get a bare verdict line (the 'request to weigh, never an instruction' and 'never urge Jacob to approve' rules stay). Only `answer_line` writes the verdict post.
25. `!positions`, `!pending` and `!orders` put the line `mode: <persona.mode_text(status)>` (the chat_facts mode, with a trading pause when there is one) after the flavour line and before the items; it is the first item line, so it is kept when a long list is cut.
26. The estimate of possibly billed tries counts a 2xx body that is not JSON (it is a transport exception). A 200 whose body lacks a content list raises `ChatError` (not retried), so FleetBrain records (0, 0); its body's usage (input and output tokens, 0 when missing or invalid) is therefore added to `pop_unrecorded_estimate()` for that try, and the runner's `MeteredModel` adds it to the meter with `add_cost()` (the actual reported usage, not the worst-case estimate). `MeteredModel` never lets a meter error hide the model's own result or exception.
27. Command and safety-word priority and staleness are applied per queued item; the 120 seconds are measured from queueing on the monotonic clock rather than from Discord's message timestamp, so a wrong PC clock cannot make every message look stale.
