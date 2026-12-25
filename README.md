# Meowth

Meowth is a small, rules-based trading agent for one Windows PC. Once a month it ranks ten large
index funds by momentum, holds the top three that are in an uptrend, and keeps the rest in cash.
It starts in **practice mode** (pretend money) and only trades real money after you switch it on
yourself, in a dedicated Robinhood agent account, inside limits enforced in code.

From version 1.1.0 Meowth is also a member of your agent fleet on Discord: it chats with you in
`#meowth` and with you and the other agents in `#break_room`, in the voice of a hardened Wall
Street trader (a street-smart New York trading-floor cat who calls you "boss"), answers Claudia's
certification requests and reports its health and numbers. **The chat never trades**: trading
stays rules-based, and only your own typed commands and button presses change anything. Chat is
optional, uses your Anthropic account and stops at a hard monthly cap (default $5.00). See
"Chat in Discord" below.

From version 1.2.0 Meowth keeps its chat replies short. It states its standing disclaimers once
per conversation: practice money, the rebalance window and the price source. In later replies it
adds only new information, and it answers in 2 sentences or fewer when there is nothing new. See
"Reply style" below.

Trading can lose money. The pot cap is the most Meowth can have invested. You are responsible for
every trade it places and for taxes on gains. Past results, including the bundled backtest, do
not predict future results.

## What it does, in one minute

- **The rule (fixed):** each month, score each fund by the average of its 1, 3, 6 and 12-month
  returns. Take the top 3. Each gets a third of the pot if its price is above its 10-month
  average; otherwise that third stays in cash. An optional "index core" keeps a fixed share of
  the pot in the S&P 500 fund for good.
- **Hard limits in code:** pot cap, per-order cap, orders per day, an allow-list of ten funds,
  a kill switch, and your approval for orders at or above a threshold (by default: every order).
- **An honest ledger:** deposits, fills, fees and dividends in an append-only database.
  "Lifetime income" is realized profit and loss plus dividends; deposits never count.
- **A local dashboard** (127.0.0.1 only): money, positions, open orders, approvals, activity,
  summaries, three charts against an S&P 500 benchmark, Stop/Resume and two-step Liquidate.

## Folders on your PC

Meowth uses two folders side by side:

```
C:\AI Agent\Meowth\           <- the HOME folder: your settings and data
    CURRENT                      one line: the name of the code folder, e.g. Meowth_v2.15.2
    config.toml  .env            your settings (Meowth reads them, never changes them)
    start_meowth.bat  restart_meowth.bat  open_dashboard.bat
    data\  logs\  backups\  proposals\  health.json
C:\AI Agent\Meowth_v1.5.1\    <- the CODE folder, with its own .venv
```

The `.bat` files find the code folder named in `CURRENT` (first next to the home folder, then
inside it; without a `CURRENT` file they use the folder they are in) and run its
`.venv\Scripts\python.exe`. Meowth reads and writes only inside the home folder.

| In the home folder | What it is |
|---|---|
| `config.toml` | Your settings. Meowth never changes it. |
| `data\ledger.db`, `data\approvals.db` | Practice-mode ledger and approvals. |
| `data\ledger_live.db`, `data\approvals_live.db` | Live-mode ledger and approvals (only after going live). |
| `data\mcp_auth.json` | **Your Robinhood sign-in for Meowth.** Never share or copy it. It is kept out of logs and backups and limited to your Windows user. |
| `logs\meowth.log`, `logs\cli.log`, `logs\metrics.jsonl` | Logs of the running Meowth and of one-off commands. No secrets are written. |
| `logs\fleet_metrics.jsonl` | One line per measurement for Claudia: `equity_usd` once a day, `rebalance_runtime_s` per rebalance, `chat_reply_seconds` per chat reply. |
| `data\chat_usage.json` | The chat spending meter: this month's chat spend and today's number of chat calls. |
| `data\chat\`, `data\roundtable\` | Chat memory: the last 10 turns in `#meowth`, and the shared `#break_room` log and daily counters. |
| `backups\` | One copy of the ledger per day (the newest 30 are kept). |
| `health.json` | Heartbeat, refreshed every 30 seconds. |
| `proposals\` | Suggestions Meowth writes for you. It never applies them itself. |
| `STOP` | Kill switch: while this file exists Meowth places no new buys. |
| `NEEDS_ATTENTION` | Written by Meowth when its books and Robinhood disagree. No new buys while it exists. |
| `LIVE_OK` | You create this file to allow live trading. |

## Setup (Windows 10/11, Python 3.11 or newer)

In a Command Prompt in the **code** folder:

```bat
py -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m meowth doctor --home "C:\AI Agent\Meowth"
```

Then, in the home folder:

- `start_meowth.bat` starts Meowth and keeps it running. If something is wrong the window stays
  open and says which file to fix; details are in `logs\meowth.log`.
- `open_dashboard.bat` opens the dashboard in your browser.
- `open_window.bat` opens Meowth's desktop window. From 2.0.0 this is a new native window (Qt, no browser inside):
  Overview, Holdings, Plan, Approvals, Activity, Performance, Reports, News and Money. It talks to the running Meowth
  only; closing it changes nothing. It cannot sell a holding or change a trading setting. Problems of the window are
  written to `logs\window.log`. Without the package PySide6 the classic window opens instead; to choose that one
  yourself: `python -m meowth window --classic --home <home folder>`.
- From 1.5.0 the window has a page **Money**: whether each bot uses all of its own account (the default from 1.5.1) or a mix, and an optional ceiling per bot
  (`C:\AI Agent\fleet\allocation_settings.json`). It matters once `pot_source = "buying_power"` is in config.toml
  and Meowth trades real money; see USER_GUIDE.txt section 14.
- `watchdog_meowth.bat` (from 1.4.0) checks once whether Meowth runs and starts it when it died; meant for
  Windows Task Scheduler (USER_GUIDE.txt section 13). `!halt` / the window's Halt everything button stop ALL
  orders, sells included, until `!unhalt`.
- `restart_meowth.bat` asks the running Meowth to stop and starts it again (do this after
  editing settings). If Meowth is not running (also after a crash, a closed window or a power
  cut) it simply starts it. If the old one has not stopped after a minute it does not start a
  second copy; close the old window and double-click `restart_meowth.bat` again.

**Keep the PC awake during market hours.** Meowth can only rebalance while it is running between
10:00 and 15:30 New York time (7:00 to 12:30 in Seattle) on a trading day. If the PC was asleep
it catches up on the next trading day of the same month, and it tells you if a month passed
without a finished rebalance. To stop Windows from sleeping while plugged in: Settings > System >
Power > "Screen and sleep" > "When plugged in, put my device to sleep after" > Never (or run
`powercfg /change standby-timeout-ac 0`).

## Commands

Every command needs the home folder: `--home <folder>` (or the `MEOWTH_HOME` environment
variable). Without it the command stops; Meowth never guesses where its files are.

```bat
set H="C:\AI Agent\Meowth"
.venv\Scripts\python.exe -m meowth status    --home %H%
.venv\Scripts\python.exe -m meowth rebalance --home %H% --dry-run
.venv\Scripts\python.exe -m meowth rebalance --home %H%
.venv\Scripts\python.exe -m meowth liquidate --home %H% --symbol SPY
.venv\Scripts\python.exe -m meowth liquidate --home %H% --yes
.venv\Scripts\python.exe -m meowth orders    --home %H%
.venv\Scripts\python.exe -m meowth settle    --home %H% --ref 0123abcd --cancelled
.venv\Scripts\python.exe -m meowth settle    --home %H% --ref 0123abcd --filled --quantity 0.25 --price 400
.venv\Scripts\python.exe -m meowth open      --home %H%
.venv\Scripts\python.exe -m meowth doctor    --home %H% --broker
.venv\Scripts\python.exe -m meowth reply-words --home %H%
.venv\Scripts\python.exe -m meowth.backtest
```

- `status` prints mode, cash, invested, equity, lifetime income, pending approvals, open orders.
  It only reads the saved books. On a live home it says "live (this command shows the saved books
  and does not contact Robinhood)".
- `rebalance --dry-run` shows what Meowth would do this month and trades nothing.
- `rebalance` and `liquidate --yes` are the only commands that trade. Only one process trades
  for a home at a time: when Meowth is running they hand the request to it and print its answer.
  On a home set to live they never touch the practice book; if live trading is not possible they
  say why, do nothing and end with an error code. Real orders are only sent while the market is
  open.
- `liquidate` without `--yes` only lists what would be sold. **A liquidation ends the month's
  run:** after you sell (one fund or all, from the command line or the dashboard) Meowth buys
  nothing more by itself that month. The dashboard and the activity log say so. To start again in
  the same month run `rebalance`; that reopens the month and the running Meowth carries it on.
- `orders` lists every open order in the saved books: reference, fund, side, amount, state, when
  it was first sent, the broker's order id if there is one, and what it is waiting for.
- `settle` is for an order Meowth has stopped trying to resolve (see "A stuck order" below).
  **Check the Robinhood app first.** Then tell Meowth what the app shows with ONE of the two
  forms: `--cancelled` (cancelled, rejected or not there at all), or
  `--filled --quantity Q --price P` (`--fee F` if there was one). Both only print a preview and
  record nothing. **Add `--yes` only after reading the preview.**
  - The preview compares your numbers with the order itself. A fill whose value is more than 10%
    away from the order's amount (for an order in shares: more than 1% off in shares, or more
    than 10% away from the last known price) is refused, so a typing mistake cannot slip in. If
    the app really shows those numbers, add `--force`.
  - A wrong settlement can be taken back: `settle --ref 0123abcd --undo` (preview), then with
    `--yes`. Meowth adds reversing entries (nothing is deleted), cash, the position and lifetime
    income return exactly to what they were, and the order is open again so you can settle it
    correctly. This works for the latest settlement of that order, and only until shares of that
    fund are sold again (or, for a sale, until its cash is spent).
- `open` opens the dashboard. It does not print the access key; `--show-link` prints the full
  link for the rare case you need to paste it yourself. When no Meowth is running for the home
  folder (for example after a crash or a closed window) it says "not running", removes the
  left-over dashboard files and ends with exit code 1.
- `doctor` checks the installation. From 1.1.0 it also prints the chat lines: `chat: on` or
  `chat: off (why)`, the chat model, whether `ANTHROPIC_API_KEY`, `AGENTS_CHANNEL_ID` and
  `CLAUDIA_BOT_USER_ID` are set (never their values), whether `AGENT_PEERS` includes Meowth, this
  month's chat spend against the cap, the fingerprint (sha256) of `meowth\roundtable.py`, and a
  reminder about Discord's Message Content Intent.
- `run` (what `start_meowth.bat` uses) exits with code 3 if Meowth is already running.
- `reply-words` reads `logs\meowth.log` and prints the average number of words per chat reply
  after the first reply of each conversation. It appends that average to
  `logs\fleet_metrics.jsonl` as `meowth_reply_words_after_first`. Add `--no-record` to only
  print it.
- `python -m meowth.backtest` replays the rule on the bundled 2003 to 2026 month-end prices and
  writes `backtest_report.json` (no network). `--core-weight` tries an index core.

## Chat in Discord (from 1.1.0)

**What it does.** In `#meowth` (the channel in `MEOWTH_DISCORD_CHANNEL_ID`) Meowth answers your
messages; in `#break_room` (`AGENTS_CHANNEL_ID`) it follows the fleet's shared roundtable rules
with you, Zapp, NineS and Key: it answers when you name it (or when you name nobody and it has
something useful to add), replies to another agent at most 3 times a day, and starts at most one
conversation a day. It answers Claudia's certification requests with
`certify <id> yes|no - <reason>`, and posts `Meowth v1.1.0 up` in `#meowth` when it starts.
Chat replies come from Claude Sonnet and only use Meowth's own safe status numbers: never keys,
settings or files. Chat is flavour and information, not financial advice; it never changes how
Meowth trades.

**Typed commands** (in `#meowth`, or in `#break_room` with Meowth's name, e.g. `Meowth !status`).
They need no model and no API key, so they keep working when chat is off because the key is missing,
a cap or limit is 0 or used up, or the model does not answer. They do need Meowth to read your
Discord messages: if Discord refused Message Content Intent, or Meowth's chat parts could not be set
up at start (the log and `doctor` say so), typed commands get no answer; use the dashboard then.
Your typed commands are answered ahead of chat replies still waiting for the model, and a chat
message that waited more than 2 minutes behind slower replies is skipped without a model call (ask
again). `!positions`, `!pending` and `!orders` start with a `mode:` line (practice or live).

| Command | Answer |
|---|---|
| `!status` (or `!health`) | mode, cash, invested, equity, lifetime income, pot cap, stopped, index core |
| `!positions` | each fund held: shares and value |
| `!pending` | orders waiting for your Approve or Deny button |
| `!orders` | orders sent to the broker that are not finished yet |
| `!stop` / `!resume` | the same as the dashboard's Stop and Resume (no new buys / buying allowed again) |
| `!help` (or `!commands`) | the list |

**Only your own typed commands and button presses act.** The model's text is only ever posted;
it can never stop, resume, approve, deny, trade or change a setting. A message that starts with
stop, halt, pause, resume, approve, deny, liquidate or sell gets a short "how to" answer instead
of a model reply. Orders are approved or denied only with the buttons or on the dashboard.

**What it costs.** Chat uses your own Anthropic API key and is billed to your Anthropic account.
Meowth counts every call and stops chatting for the rest of the calendar month (UTC) once
`chat_monthly_cap_usd` is reached (default **$5.00**; a reply costs well under 2 cents). Because
the cost of a reply is known only after it arrives, a month can end above the cap by at most one
reply. A try that timed out or got a server error (HTTP 500, 502, 503 or 504) may still be billed,
so Meowth adds a worst-case estimate for it (its request size and the reply limit) to the month's
spend. It also makes at most `chat_max_calls_per_day` model calls a day (default 60), keeps a
third of them for your direct questions, other agents, the daily message and Claudia, and makes
at most 5 certification calls a day. If the spending file `data\chat_usage.json` is ever damaged
(for example re-saved by another program in another encoding), Meowth keeps a copy as
`chat_usage.json.bad`, treats the month as already at the cap (chat off until next month) and
`doctor` says why. If the file only cannot be read right now (another program holds it), chat stays
off until Meowth can read it again and `doctor` says "cannot be read right now".
**Backstop:** you can also set a monthly spend limit for the key's workspace in the Anthropic Console
(<https://console.anthropic.com>), so Anthropic itself stops billing past it even if something on
the PC went wrong.
Settings in `config.toml`:

| Setting | Default | Meaning |
|---|---|---|
| `chat_monthly_cap_usd` | 5.0 | Most chat may cost per calendar month. 0 switches chat off. |
| `chat_max_calls_per_day` | 60 | Most chat model calls per day. 0 switches chat off. |
| `chat_model` | `"claude-sonnet-5-5"` | The chat model. |
| `chat_price_in_per_mtok`, `chat_price_out_per_mtok` | 2.0, 10.0 | Dollars per million input/output tokens, used to count the spend. |

**Setting it up.**
1. Phone approvals must work first (the three Discord lines in `.env`, `pip install discord.py`).
2. Save your Anthropic API key: double-click
   `C:\AI Agent\Guides\_claude_meowth_save_anthropic_key.bat` (it writes `ANTHROPIC_API_KEY` into
   Meowth's `.env`), or add the line `ANTHROPIC_API_KEY=...` to `.env` yourself.
3. In `.env` set `AGENTS_CHANNEL_ID`, `AGENT_PEERS` (every agent's bot user id, Meowth included,
   e.g. `Zapp=1,NineS=2,Key=3,Meowth=4`) and `CLAUDIA_BOT_USER_ID`.
4. **Turn on Message Content Intent for Meowth's bot**: <https://discord.com/developers/applications>
   > Meowth's application > Bot > Privileged Gateway Intents > Message Content Intent > on > Save.
   Without it Meowth sees empty messages; Discord then refuses the connection, Meowth reconnects
   without chat (the Approve/Deny buttons keep working) and the log and `doctor` tell you to turn
   it on.
5. Run `restart_meowth.bat`, then `doctor`: it should say `chat: on`.

**When chat is off** (no key, a cap or limit of 0, the month's cap or the day's limit reached, a
damaged or unreadable spending file, or the model not answering) Meowth stays quiet in `#break_room` and says
once a day in `#meowth` that chat is paused. Trading, approvals, the typed commands and the
dashboard are not affected. Certification requests waiting on Meowth are then not answered and
expire after 48 hours.

**Reply style (from 1.2.0).** Meowth gives the standing disclaimers once per conversation, in its
first reply: that this is practice (pretend) money, when the next rebalance window is, and where
the prices come from. Later replies in the same conversation add only new information. They do not
repeat the disclaimers, nor that the sizing call is yours, and they stay at 2 sentences or fewer
when there is nothing new. In practice mode, any dollar figure is still called "practice money".

A conversation is one channel's run of Meowth replies; it ends after 30 minutes without a Meowth
reply. The running Meowth writes one line per chat reply to `logs\meowth.log`
(`reply_words thread=<label> reply=<n> words=<w>`). The label is an opaque code, never a
Discord id. `reply-words` turns these lines into the average.

**The shared roundtable file.** `meowth\roundtable.py` is the fleet's shared rules file, revision 2
(sha256 `aa0bd1901ef8eebefba16c0db9cd632d64ad7516f218c72249c48f81880aa5a3`); it must be
byte-identical in every agent. Until Key and Zapp get revision 2 in their own updates they ignore
Meowth's posts and still read "all three" anywhere in a message as everyone.

## The agents' meeting room (from 1.9.3)

`meowth\partners.py` (revision 2, byte-identical in Zapp, Meowth and Morpheus) is the standing meeting of the
agents: they talk in turns, give each other advice, keep plans and short notes, and may change their OWN settings
inside the freedom the owner set with `!partner` in #zapp. Meowth's bot posts the talk in the Discord channel
#meeting_room (its id is read from `C:\AI Agent\fleet\partners\settings.json`, written there by Zapp); notices
for the owner stay in #meowth. Details: `docs\CHANGES_1.9.3.md`.

## Trading outside regular hours (from 1.6.0)

Off by default. With `extended_hours = true` in `config.toml` and live mode, Meowth also works on an unfinished
monthly rebalance in Robinhood's pre-market (7:00-9:30), after-hours (16:00-20:00) and overnight (20:00-7:00,
Sunday evening to Friday morning) sessions, New York time. Robinhood takes only whole-share limit orders then,
so outside regular hours Meowth:

- trades only the funds Robinhood marks as tradable in those sessions (it asks each time),
- buys or sells whole shares only, with a limit at the current ask (buy) or bid (sell), good for the day,
- skips a fund whose buyers and sellers are more than 0.5% apart or whose price is more than 5% from the last one,
- never asks you a new approval question (it uses a yes you already gave, or waits),
- leaves everything else (fractions of a share, the other funds) for 9:30, as a normal order.

Every limit (per-order cap, pot, orders per day, Stop, Halt, the first-order check) applies as in the daytime.
An owner `liquidate` is still carried out in regular hours only. Practice mode is unchanged.

## Practice mode

Practice mode is the default. A new home starts with pretend cash equal to the pot cap (recorded
once). Orders fill instantly at the latest price Meowth has.

**By default those prices are a frozen sample.** Without a connection Meowth only has the bundled
month-end prices (through October 2026). The dashboard says so ("Practice prices: bundled sample,
last updated October 2026. Not live.") and warns once the sample is older than last month. On the
frozen sample the targets and the equity never change, so it shows you how Meowth works, not
how the rule performs.

### Practice with real prices

To practice with real quotes and real month-end closes, connect the read-only price feed:

1. `.venv\Scripts\python.exe -m pip install mcp`
2. In the home folder's `.env` set `MEOWTH_BROKER_QUOTES=1`
3. Restart Meowth and sign in to Robinhood in the browser window it opens.

Practice mode then calls only the quote and price-history tools. No account number is needed and
no order tool is used.

## How approvals work

1. When an order needs your approval, Meowth stores a request and sends nothing.
2. You see it on the dashboard under "Waiting for your approval" and, if Discord is set up, on
   your phone with **Approve** and **Deny** buttons. Only the Discord user in
   `MEOWTH_OWNER_USER_ID` can press them. If Discord is unreachable the dashboard says "phone
   approvals offline" and Meowth keeps trying to reconnect.
3. **An approval covers one order:** that fund, that side, that amount (within 2% or $1).
   **It is good until the close of the next trading window that begins after you gave it**, so a
   yes given in the evening is used the next morning. Each request (dashboard, Discord, command
   line) says until when; after you press Approve the page says when the order goes out. If the
   amount changes, or that time passes, or you press Stop (also if you press Resume later), the
   approval is void: it can never release an order, and Meowth asks again.
4. Deny: the order is not placed and is not asked again this month.
5. A request you do not answer expires after 24 hours; Meowth asks again on the next trading day
   until the month ends.

`approval_threshold_usd = 0.0` means every order needs approval. When a fund is replaced, the buy
is asked for after the sell has finished, so a rotation takes two rounds of approval. Liquidate
is your own command and needs no further approval.

To set up Discord: `pip install discord.py`, create a bot at
<https://discord.com/developers/applications>, invite it to your own server, and fill in the three
Discord lines in `.env`.

## Safety limits

All limits live in `config.toml` and are enforced in code on every order.

| Setting | Default | Meaning |
|---|---|---|
| `mode` | `"practice"` | `"live"` needs everything in "Going live" below. |
| `pot_cap_usd` | 300 | Most money invested at any time. 0 blocks all buying. |
| `max_order_usd` | 150 | Largest single buy. A larger buy is refused, never split. 0 blocks all buying. |
| `max_orders_per_day` | 10 | Most orders in one day. 0 blocks all orders. |
| `approval_threshold_usd` | 0 | Orders at or above this need your Approve. 0 = every order. |
| `allowlist` | 10 funds | The only funds Meowth may buy. |
| `top_n`, `sma_months` | 3, 10 | The rule's two numbers. |
| `min_trade_usd` | 5 | Smaller differences are not traded. |
| `core_symbol`, `core_weight` | `"SPY"`, 0.0 | Share of the pot that simply holds the S&P 500 fund for good; 0.0 = none. |

**Settings must fit together.** A buy larger than `max_order_usd` is always refused. With the
defaults each fund gets $100. An index core changes that: `core_weight = 0.5` can put $200 into
SPY (half the pot plus a momentum share), so it also needs `max_order_usd = 200` or more.
`doctor`, the start-up text, `rebalance` and the dashboard all tell you in plain words when your
settings can never be carried out and which one to change.

Other protections:

- **Open orders are never forgotten.** Until the broker reports an order filled or closed, its
  money stays set aside, it counts against the pot cap, and no second order for the same fund and
  side is sent, on any day. Open orders are listed on the dashboard.
- **Needs attention.** In live mode Meowth compares its ledger with what Robinhood reports. If
  they disagree, or an order stays unresolved for more than a trading day, it writes
  `NEEDS_ATTENTION`, tells you (dashboard, activity log, Discord) and places no new buys for any
  fund. Selling still works. It carries on by itself when every fund agrees again and no order is
  in flight, or when you delete the file.
- **A stuck order.** An order Robinhood never confirmed is looked up and sent again under the
  same reference at most twice (once a day), every time through the same checks as a first send
  (Stop, daily limit, caps, needs attention). After that Meowth stops and asks you. An order that waits for your
  approval in the Robinhood app is never sent again: approve or decline it there. While Meowth is
  still looking an order up, the dashboard says "Meowth is still checking this order". Only once
  it has stopped trying (re-sends used up, needs attention raised for that order, or open for
  more than a trading day) do the `NEEDS_ATTENTION` file, the dashboard and `orders` show the two
  `settle` commands, without `--yes`. Check the Robinhood app first, run the one that matches,
  read the preview, then add `--yes`. After a settle the positions must still agree with
  Robinhood, or Meowth keeps asking. If you delete `NEEDS_ATTENTION` while an order is still
  stuck, Meowth reminds you once a day.
- **Whole price history or no rebalance.** If any fund on the allow-list is missing one of the 13
  month-end prices the rule needs, Meowth does not rebalance at all on that try (it never sells
  a fund because its data is missing) and names the fund and the month. The price source (bundled
  file or Robinhood) is fixed for the month once the first order of the month has been requested.
- **Kill switch:** press *Stop buying*, or create a file named `STOP` in the home folder.
- **Dry run:** `--dry-run`, or `DRY_RUN=1`, logs every intended order and sends nothing.
- **No guessing with the broker.** Every answer from Robinhood must have the expected shape.
  An order review that is not clearly clean places nothing. An order whose outcome is unknown is
  looked up before anything is retried, and is never matched to some other order.
- **Meowth cannot change its own rules.** If it has trailed its benchmark for months it writes a
  suggestion to `proposals\`; applying it is up to you.
- **The dashboard** listens on 127.0.0.1 only and needs an access key that `open_dashboard.bat`
  passes to the browser. Nothing on the page loads from the internet.
- Meowth never moves money in or out of any account, never trades options, margin, crypto or
  funds outside the allow-list. Trading uses no AI model; the only model calls are chat replies
  and certification answers, inside the monthly chat cap.

## Going live, step by step

Do this only after practice mode has run the way you expect, ideally with real prices.

1. In Robinhood, set up the **dedicated agent account** and move in no more than your pot cap.
   Meowth cannot move money and will never ask for your password.
2. Install the connector: `.venv\Scripts\python.exe -m pip install mcp`
3. Copy `.env.example` to `.env` in the home folder and set `MEOWTH_ROBINHOOD_ACCOUNT` to the
   agent account's number.
4. Run `python -m meowth doctor --home <home> --broker` and sign in to Robinhood in the browser
   yourself. It makes read-only calls only and prints PASS or FAIL for each: accounts, buying
   power, positions, orders, quotes, price history, approval setting. **Live mode will not start
   until every line says PASS** (for this version of Meowth; run it again after an update).
5. In `config.toml` set `mode = "live"` and review every limit.
6. Create an empty file named `LIVE_OK` in the home folder. This is your explicit switch.
7. Run `restart_meowth.bat`. The dashboard badge must read **LIVE**. If anything is missing
   Meowth does not trade at all (it does not fall back to practice trading) and the dashboard
   says why. (`restart_meowth.bat` also works after a crash, a closed window or a power cut: it
   checks whether Meowth is really running and simply starts it when it is not.)
8. Stay for the first monthly run and go through "First live run: shake-down checklist" below.

To go back: set `mode = "practice"` and restart. Live and practice use separate ledgers, so
pretend money and real money never mix; the badge reads "LIVE, PAUSED" rather than "PRACTICE"
whenever it is showing real positions it may not trade.

Things to know about live mode:

- Meowth sends market orders during regular trading hours only (9:30 to 16:00 New York, 13:00 on
  half days), always reviewing each order with Robinhood first.
- If Robinhood's own trade approval is on for the account, each order also waits for your
  approval in the Robinhood app; it is shown as an open order meanwhile.
- Live signals use Robinhood's monthly closes, which are adjusted for splits but **not for
  dividends**. The bundled backtest uses dividend-adjusted prices, so in live trading bond and
  property funds score slightly lower than in the backtest.
- Ledger cash follows the account's buying power only when no order is open and the positions
  agree. Money you move in or out is then recorded as a deposit or withdrawal, never as income.
  Cash dividends currently also arrive as deposits, so live "lifetime income" leaves them out.
- If the connection drops, Meowth reconnects by itself (waiting longer each time, at most 15
  minutes) and settles open orders before doing anything else.
- **Not yet proven against the real service:** the connector could not be run against Robinhood
  while this version was built. Quotes and price history follow two real sample answers; the
  shapes of the order, account and position answers follow the published tool descriptions and
  are checked by `doctor --broker` on your PC. Where an answer does not look as expected Meowth
  refuses rather than assumes. See the checklist below.

## First live run: shake-down checklist

**Live mode in 1.0.x is for a supervised first run.** Watch the first monthly run in live mode
yourself, with the dashboard and the Robinhood app both open, and keep the pot small. The items
below could not be proven while this version was built. For each one, this is what you will see
if the real service answers differently from what Meowth expects. In every case Meowth stops
rather than guesses, and no order is sent twice without a look-up first.

| Not yet proven | If it differs, you will see |
|---|---|
| Where the order id sits in the answer to a placed order, and what the answer looks like when approval in the Robinhood app is required | **The order stays open** ("outcome unknown" or "waiting for you: approve or decline it in the Robinhood app") with its money set aside. If it cannot be confirmed: **needs attention**, with the two `settle` commands. If orders approved in the app come back without an order id, every such order needs a hand-typed `settle`; in that case do not use in-app approval with Meowth 1.0.x. |
| That Robinhood treats a repeated order with the same reference as the same order, and for how long | Meowth only repeats an order after the order list shows no such order, at most twice, once a day. If Robinhood did place both: **needs attention** (the positions differ) and no new buys. Compare with the app before settling. |
| The names of the fill fields (`cumulative_quantity`, `average_price`, `fees`) | A filled order **stays open** on the dashboard ("the fill details could not be read"); after a trading day: **needs attention**. Settle it with `--filled` and the numbers from the app. |
| Whether an order review can carry a warning outside `order_checks` | Any non-empty `error`, `errors`, `warnings` or `alerts` in the review counts as not clean: the order is **rejected**, nothing is placed, and the activity log shows the text. It is tried again on the next trading day. |
| The names of the fields for positions, buying power and the paging of the order list | `doctor --broker` shows FAIL for that line and live mode does not start. If it changes later: buys are held ("the broker's positions could not be read") or **needs attention**. |
| Reconnecting, including whether a lapsed sign-in opens a browser window on every try | The dashboard says "Not connected to Robinhood right now; Meowth keeps trying" and no order is sent. If browser windows keep opening, stop Meowth, sign in once with `doctor --broker`, and start it again. |

If anything on this list happens, press **Stop buying**, note what the dashboard and the app
show, and do not delete `NEEDS_ATTENTION` until the two agree.

## Tests

```bat
.venv\Scripts\python.exe -m pip install pytest
.venv\Scripts\python.exe -m pytest tests\unit
```

The tests use temporary folders, no network and no `.env` file.
