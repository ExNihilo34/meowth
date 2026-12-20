# Meowth 1.10.0 (2026-12-07)

Built by Claude on Jacob's request of 2026-12-07 ("Please make this an integral function of both apps and agents",
after "Please run a check on the news to inform future strategy"), project thread "Agentic Economic Strategy".

1.10.0 = 1.9.9 (the version live today) + **market news, read-only**, + **the Event guard switch, which is OFF**.
With the guard OFF (as shipped) Meowth trades exactly as 1.9.9 does. `config.toml` is not touched: the settings
of 1.9.8.1 (VOO and VTI grouped with SPY) stay as they are.

## What you will see

| Where | What |
|---|---|
| Meowth's own window: new **News** tab (between Activity and Money) | The top headlines for the stock market, most important first, each with why ("you hold QQQ", "Fed", "official source"), the "what it may mean for you" line when there is one, and a link to open it. On the right: **What it suggests** (one plain line, advice only), **Coming up** (Fed decisions, CPI and jobs reports, in your time), **Event guard** (ON/OFF in words, the test result, and the switch) and **Sources** (which feeds answered; **Check now** reads them once). |
| The Meowth desktop app (Fleet Apps 1.6.0, installed separately) | The same News page, with the same switch. |
| Pocket 1.2.0 on the iPhone (installed separately) | A News page under More. It only shows; the switch is on the PC. |
| Discord `#meowth` | At most **3 news posts a day**, only for high-importance items, at least 2 hours apart, through the same route as Meowth's other notices. |
| `logs\meowth.log` at start | `News: on (every 30 min, read-only)` |

Meowth has no weekly report, so there is no weekly news section.

## How the news works

- `meowth\newsdesk.py` is **one identical file in Meowth 1.10.0 and Zapp 6.2.0** (its hash is pinned in both test
  suites). It reads **free RSS/Atom feeds only**, no keys: the Federal Reserve (monetary policy press releases and
  speeches), the BLS (CPI, jobs report), SEC press releases, Nasdaq (markets, stocks), MarketWatch, CNBC markets,
  and Yahoo Finance per-fund feeds for the six largest holdings. All 13 answered in the first live test. It refuses
  any feed that contains XML entity tricks.
- It runs in **its own background thread every 30 minutes** (first check 90 seconds after start). It never runs
  inside the trading loop and never blocks it. The main loop only hands it the list of funds held (at most every 10
  minutes, from the ledger it already reads). A feed that fails is logged and skipped.
- **Importance** is a transparent points rule (no AI): official source +25, a fund you hold named in the headline
  +35, a fund on your list +10, topic words (groups: Fed and rates, inflation and jobs, crypto, healthcare and biotech, tech and AI, market structure) + points per topic, set per agent, big
  words ("crash", "surge", "record") +20, older than a day -15. 70+ = high, 40+ = medium.
- **"What it may mean"**: for high-importance items only, at most **3 a day**, Meowth's own chat model writes one or
  two plain sentences. It is counted by the same spending meter as the chat (Meowth's monthly cap and the fleet's
  daily budget). With no budget left or no key there is simply no such line.
- **Calendar**: Fed decisions, CPI and jobs-report dates through 2027, from federalreserve.gov and bls.gov (checked
  2026-12-07), converted with the US daylight-saving rule.
- The news log is `data\news\news.json` (deduplicated, at most 400 items, 10 days) and `data\news\posted.json`.

## The Event guard (OFF)

With the guard ON, the **automatic monthly rebalance does not start on a scheduled Fed decision day** (New York
date); it runs on the next trading day inside the usual window. A run that already started is never held,
"Rebalance now" is never held, and **sells and stops are never held back**. Any error in the check: nothing is held.

- Only you can switch it, in Meowth's window (News tab) or the Meowth desktop app. ON needs the typed word
  **GUARD**; OFF asks yes/no. The setting is `data\owner\event_guard.json` with `set_by: owner-app`, written only by
  that switch. The meeting room, chat, `!commands`, the dashboard API and other agents have no way to change it (a
  test checks that only the window's code calls the writer). A missing or damaged file means OFF.

**Tested** (`Meowth\strategy_research_2026-12-07_event_guard\results.md`): 12 years, Jan 2015 to Dec 2026, 144
monthly rebalances. Only **7 of 144** started on a Fed day.

| | Ending value of 1.00 | Max drawdown | Orders |
|---|---:|---:|---:|
| A, 10 funds, guard OFF | 2.418 | -17.4% | 748 |
| A, 10 funds, guard ON | 2.405 (-0.54%) | -17.9% | 748 |
| B, today's 59 funds, guard OFF | 3.207 | -45.5% | 1111 |
| B, today's 59 funds, guard ON | 3.283 (+2.4%, almost all from Nov 2023) | -46.0% | 1111 |

The two versions disagree in sign and each difference is about one standard error: it is noise. **No first trading
day from December 2026 to November 2027 is a Fed day**, so the guard would not act for at least a year.
**Recommendation: leave it OFF.** There is **no headline-sentiment backtest**: free feeds keep only a few days of
headlines, so "trade on the news" cannot be tested honestly, and 1.10.0 never trades on headlines.

## Files

| File | What |
|---|---|
| `meowth\newsdesk.py` (new) | the shared news desk |
| `meowth\news_side.py` (new) | Meowth's side: holdings list for the news thread, the "what it may mean" line on the chat meter, Discord posts |
| `meowth\runner.py` | `Loop._event_guard_holds` (called in `monthly`, after the "is it due" check); starts the news thread |
| `meowth\window.py` | the News tab and the guard switch |
| `meowth\__init__.py`, `home_template\CURRENT`, `README.md` | version 1.10.0 |
| `tests\unit\test_v1100_news.py` (new) | 12 tests |
