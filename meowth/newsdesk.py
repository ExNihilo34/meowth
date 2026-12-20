"""newsdesk.py - read-only market news and a calendar of scheduled market events.

ONE identical file in Zapp (zapp/newsdesk.py) and Meowth (meowth/newsdesk.py); its sha256 is pinned in both
agents' tests, so change it in one place, copy it to the other and run both test suites.

What it does
- Every 30 minutes (in its own daemon thread, never inside the trading loop) it reads a few free RSS feeds that
  need no key: the Federal Reserve, the Bureau of Labor Statistics, the SEC, Nasdaq, MarketWatch, CNBC, Yahoo
  Finance per symbol, and crypto news sites.
- It tags every headline with plain topics (Fed and rates, inflation and jobs, crypto, healthcare and biotech,
  tech and AI, market structure), notes whether it names something the agent holds or may trade, and gives it an
  importance score from simple keyword rules that are listed below and shown with the item ("why").
- It keeps a small built-in calendar of scheduled events (Fed decisions, CPI and jobs reports) from the official
  sources, so the apps can show what is coming up.
- It writes everything to <home>/data/news/news.json (deduplicated, at most MAX_ITEMS items, older than
  KEEP_DAYS days dropped). The apps and Pocket only READ that file.

What it never does
- It never places, cancels or changes an order, a limit, a coin or stock list or a setting. The only link to
  trading is the owner's Event guard (event_guard_* below), which is OFF unless the owner switched it on in the
  agent's own app; the guard file is written only by the app's switch (set_event_guard) after the owner typed the
  confirmation word.
- Any failure (no internet, a broken feed, a full disk) is logged and swallowed: news can never stop trading.

Sources of the calendar (checked 2026-12-07):
- FOMC: https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm and fomchistorical<year>.htm. The policy
  statement is released at 2:00 p.m. New York time on the last day of the meeting.
- CPI: https://www.bls.gov/bls/news-release/cpi.htm (every past release) and
  https://www.bls.gov/schedule/news_release/cpi.htm (to Dec 2027), released 8:30 a.m. New York time.
- Jobs (Employment Situation): https://www.bls.gov/schedule/news_release/empsit.htm, 8:30 a.m. New York time.
"""
from __future__ import annotations

import hashlib
import html
import json
import logging
import os
import re
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Dict, Iterable, List, Optional

REVISION = 1
INTERVAL_SECONDS = 30 * 60          # how often the feeds are read
FIRST_DELAY_SECONDS = 90            # wait after the agent starts, so start-up work goes first
TIMEOUT_SECONDS = 15
MAX_BYTES = 3_000_000
MAX_ITEMS = 400
KEEP_DAYS = 10
TOP_ITEMS = 40                      # items written to news.json for the apps
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AgentNewsDesk/1.0"
ALERTS_PER_DAY = 3                  # at most this many news posts to Discord per day (UTC)
ALERT_MIN_GAP_SECONDS = 2 * 3600    # and at least this long between two posts
SUMMARIES_PER_DAY = 3               # LLM "what this means for me" summaries per day (high items only)
SOON_HOURS = 72                     # a Fed decision or CPI report this close is the app's headline line

YAHOO = "https://feeds.finance.yahoo.com/rss/2.0/headline?s={symbol}&region=US&lang=en-US"

# id -> (name, url, official, kind). official sources get +25 importance.
FEEDS: Dict[str, tuple] = {
    "fed_monetary": ("Federal Reserve (monetary policy)", "https://www.federalreserve.gov/feeds/press_monetary.xml",
                     True, "macro"),
    "fed_speeches": ("Federal Reserve (speeches)", "https://www.federalreserve.gov/feeds/speeches.xml", True,
                     "macro"),
    "bls_cpi": ("BLS (consumer prices)", "https://www.bls.gov/feed/cpi.rss", True, "macro"),
    "bls_jobs": ("BLS (jobs report)", "https://www.bls.gov/feed/empsit.rss", True, "macro"),
    "sec_press": ("SEC press releases", "https://www.sec.gov/news/pressreleases.rss", True, "macro"),
    "nasdaq_markets": ("Nasdaq (markets)", "https://www.nasdaq.com/feed/rssoutbound?category=Markets", False,
                       "stocks"),
    "nasdaq_stocks": ("Nasdaq (stocks)", "https://www.nasdaq.com/feed/rssoutbound?category=Stocks", False,
                      "stocks"),
    "marketwatch": ("MarketWatch (top stories)", "https://feeds.content.dowjones.io/public/rss/mw_topstories",
                    False, "stocks"),
    "cnbc_markets": ("CNBC (markets)",
                     "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258", False,
                     "stocks"),
    "cointelegraph": ("Cointelegraph", "https://cointelegraph.com/rss", False, "crypto"),
    "decrypt": ("Decrypt", "https://decrypt.co/feed", False, "crypto"),
    "coindesk": ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/", False, "crypto"),
}
AGENT_FEEDS = {
    "Zapp": ["fed_monetary", "bls_cpi", "bls_jobs", "sec_press", "marketwatch", "cointelegraph", "decrypt",
             "coindesk"],
    "Meowth": ["fed_monetary", "fed_speeches", "bls_cpi", "bls_jobs", "sec_press", "nasdaq_markets",
               "nasdaq_stocks", "marketwatch", "cnbc_markets"],
}
AGENT_YAHOO_MAX = {"Zapp": 2, "Meowth": 6}   # per-symbol Yahoo feeds (largest holdings first)

# ------------------------------------------------------------------------------------------- the topic rules
TOPICS: Dict[str, tuple] = {
    "fed_rates": ("Fed and rates", (
        "federal reserve", "fomc", "the fed", "fed's", "fed chair", "powell", "rate cut", "rate hike",
        "rate cuts", "rate hikes", "interest rate", "interest rates", "basis point", "basis points",
        "monetary policy", "treasury yield", "treasury yields", "bond yields", "discount rate", "federal funds",
        "rate decision", "cuts rates", "raises rates", "holds rates", "lowers rates", "rate-cut", "rate-hike")),
    "inflation_jobs": ("Inflation and jobs", (
        "inflation", "cpi", "consumer price", "consumer prices", "pce", "producer price", "ppi", "payroll",
        "payrolls", "jobs report", "unemployment", "jobless", "nonfarm", "labor market", "wages", "employment")),
    "crypto": ("Crypto", (
        "bitcoin", "btc", "ether", "ethereum", "crypto", "cryptocurrency", "stablecoin", "stablecoins",
        "blockchain", "defi", "solana", "xrp", "dogecoin", "altcoin", "altcoins", "memecoin", "coinbase",
        "binance", "token", "tokens")),
    "healthcare_biotech": ("Healthcare and biotech", (
        "fda", "biotech", "pharma", "pharmaceutical", "drugmaker", "clinical trial", "vaccine", "medicare",
        "medicaid", "healthcare", "health care", "hospital", "drug prices")),
    "tech_ai": ("Tech and AI", (
        "artificial intelligence", "ai", "nvidia", "chip", "chips", "chipmaker", "semiconductor",
        "semiconductors", "openai", "data center", "data centers", "software", "microsoft", "apple",
        "alphabet", "google", "amazon", "meta", "tesla", "broadcom")),
    "market_structure": ("Market structure", (
        "sec", "etf", "etfs", "listing", "delisting", "delist", "trading halt", "halted", "circuit breaker",
        "short selling", "regulator", "regulators", "regulation", "nasdaq", "nyse", "exchange", "settlement",
        "index rebalance", "stock split", "robinhood")),
}
# importance points per topic, per agent (what matters for THIS agent)
TOPIC_POINTS = {
    "Zapp": {"fed_rates": 25, "inflation_jobs": 20, "crypto": 20, "market_structure": 10, "tech_ai": 0,
             "healthcare_biotech": 0},
    "Meowth": {"fed_rates": 25, "inflation_jobs": 20, "crypto": 0, "market_structure": 10, "tech_ai": 10,
               "healthcare_biotech": 10},
}
BIG_WORDS = ("emergency", "surprise", "unexpected", "unexpectedly", "plunge", "plunges", "crash", "crashes",
             "soar", "soars", "surge", "surges", "record high", "bankrupt", "bankruptcy", "hack", "hacked",
             "exploit", "default", "recession", "rate cut", "rate hike", "cuts rates", "raises rates",
             "sell-off", "selloff", "liquidation", "liquidations", "halted", "trading halt", "charges")
OFFICIAL_POINTS, BIG_POINTS, HOLDING_POINTS, WATCH_POINTS, OLD_PENALTY = 25, 20, 35, 10, 15
HIGH, MEDIUM = 70, 40
# tickers that are also ordinary English words: matched only through a name ("Chainlink"), never as a word
TICKER_WORDS = {"A", "AN", "ARE", "AT", "BE", "BIG", "CAN", "CAT", "DAY", "DO", "FOR", "FUN", "GAS", "GO", "HE",
                "HOT", "IT", "KEY", "LOVE", "ME", "MOVE", "NEAR", "NOW", "ON", "ONE", "OP", "OR", "OUT", "PEOPLE",
                "REAL", "RUN", "SO", "SUN", "TOP", "TRUMP", "UP", "US", "WE", "WIN", "AI", "ALL", "ANY", "NEW",
                "BAT", "LINK", "SAFE", "SEI", "PUMP", "MEME", "BONK", "TURBO", "SAND", "MASK", "API", "ETF",
                "CEO", "IPO", "SEC", "GDP", "CPI", "FED", "USA", "USD"}
COIN_NAMES = {"BTC": "bitcoin", "ETH": "ethereum", "SOL": "solana", "XRP": "xrp", "DOGE": "dogecoin",
              "ADA": "cardano", "AVAX": "avalanche", "LINK": "chainlink", "DOT": "polkadot", "LTC": "litecoin",
              "BCH": "bitcoin cash", "SHIB": "shiba inu", "PEPE": "pepe", "XLM": "stellar", "UNI": "uniswap",
              "AAVE": "aave", "SUI": "sui", "HBAR": "hedera", "TON": "toncoin", "ARB": "arbitrum",
              "OP": "optimism", "NEAR": "near protocol", "ETC": "ethereum classic", "XTZ": "tezos",
              "COMP": "compound", "ALGO": "algorand", "TRUMP": "trump coin", "BONK": "bonk", "WIF": "dogwifhat",
              "ONDO": "ondo", "VIRTUAL": "virtuals", "RENDER": "render", "HYPE": "hyperliquid", "USDC": "usdc"}

# ------------------------------------------------------------------------------------------- the calendar
# FOMC: the last day of each scheduled meeting (the decision day; statement 2:00 p.m. New York time).
FOMC_DECISIONS = """
2015-01-28 2015-03-18 2015-04-29 2015-06-17 2015-07-29 2015-09-17 2015-10-28 2015-12-16
2016-01-27 2016-03-16 2016-04-27 2016-06-15 2016-07-27 2016-09-21 2016-11-02 2016-12-14
2017-02-01 2017-03-15 2017-05-03 2017-06-14 2017-07-26 2017-09-20 2017-11-01 2017-12-13
2018-01-31 2018-03-21 2018-05-02 2018-06-13 2018-08-01 2018-09-26 2018-11-08 2018-12-19
2019-01-30 2019-03-20 2019-05-01 2019-06-19 2019-07-31 2019-09-18 2019-10-30 2019-12-11
2020-01-29 2020-04-29 2020-06-10 2020-07-29 2020-09-16 2020-11-05 2020-12-16
2021-01-27 2021-03-17 2021-04-28 2021-06-16 2021-07-28 2021-09-22 2021-11-03 2021-12-15
2022-01-26 2022-03-16 2022-05-04 2022-06-15 2022-07-27 2022-09-21 2022-11-02 2022-12-14
2023-02-01 2023-03-22 2023-05-03 2023-06-14 2023-07-26 2023-09-20 2023-11-01 2023-12-13
2024-01-31 2024-03-20 2024-05-01 2024-06-12 2024-07-31 2024-09-18 2024-11-07 2024-12-18
2025-01-29 2025-03-19 2025-05-07 2025-06-18 2025-07-30 2025-09-17 2025-10-29 2025-12-10
2026-01-28 2026-03-18 2026-04-29 2026-06-17 2026-07-29 2026-09-16 2026-10-28 2026-12-09
2027-01-27 2027-03-17 2027-04-28 2027-06-09 2027-07-28 2027-09-15 2027-10-27 2027-11-17
""".split()
# Unscheduled (emergency) FOMC actions: shown in history, never used by the guard (nobody knew them in advance).
FOMC_UNSCHEDULED = ["2020-03-03", "2020-03-15"]
# CPI release days (8:30 a.m. New York time).
CPI_RELEASES = """
2015-01-16 2015-02-26 2015-03-24 2015-04-17 2015-05-22 2015-06-18 2015-07-17 2015-08-19 2015-09-16 2015-10-15
2015-11-17 2015-12-15 2016-01-20 2016-02-19 2016-03-16 2016-04-14 2016-05-17 2016-06-16 2016-07-15 2016-08-16
2016-09-16 2016-10-18 2016-11-17 2016-12-15 2017-01-18 2017-02-15 2017-03-15 2017-04-14 2017-05-12 2017-06-14
2017-07-14 2017-08-11 2017-09-14 2017-10-13 2017-11-15 2017-12-13 2018-01-12 2018-02-14 2018-03-13 2018-04-11
2018-05-10 2018-06-12 2018-07-12 2018-08-10 2018-09-13 2018-10-11 2018-11-14 2018-12-12 2019-01-11 2019-02-13
2019-03-12 2019-04-10 2019-05-10 2019-06-12 2019-07-11 2019-08-13 2019-09-12 2019-10-10 2019-11-13 2019-12-11
2020-01-14 2020-02-13 2020-03-11 2020-04-10 2020-05-12 2020-06-10 2020-07-14 2020-08-12 2020-09-11 2020-10-13
2020-11-12 2020-12-10 2021-01-13 2021-02-10 2021-03-10 2021-04-13 2021-05-12 2021-06-10 2021-07-13 2021-08-11
2021-09-14 2021-10-13 2021-11-10 2021-12-10 2022-01-12 2022-02-10 2022-03-10 2022-04-12 2022-05-11 2022-06-10
2022-07-13 2022-08-10 2022-09-13 2022-10-13 2022-11-10 2022-12-13 2023-01-12 2023-02-14 2023-03-14 2023-04-12
2023-05-10 2023-06-13 2023-07-12 2023-08-10 2023-09-13 2023-10-12 2023-11-14 2023-12-12 2024-01-11 2024-02-13
2024-03-12 2024-04-10 2024-05-15 2024-06-12 2024-07-11 2024-08-14 2024-09-11 2024-10-10 2024-11-13 2024-12-11
2025-01-15 2025-02-12 2025-03-12 2025-04-10 2025-05-13 2025-06-11 2025-07-15 2025-08-12 2025-09-11 2025-10-24
2025-12-18 2026-01-13 2026-02-13 2026-03-11 2026-04-10 2026-05-12 2026-06-10 2026-07-14 2026-08-12 2026-09-11
2026-10-14 2026-11-10 2026-12-10 2027-01-13 2027-02-11 2027-03-10 2027-04-13 2027-05-12 2027-06-10 2027-07-14
2027-08-11 2027-09-14 2027-10-14 2027-11-10 2027-12-10
""".split()
# Jobs report (Employment Situation) days, 8:30 a.m. New York time: the published schedule only.
JOBS_RELEASES = """
2026-11-06 2026-12-04 2027-01-08 2027-02-05 2027-03-05 2027-04-02 2027-05-07 2027-06-04 2027-07-02 2027-08-06
2027-09-03 2027-10-08 2027-11-05 2027-12-03
""".split()
CALENDAR_CHECKED = "2026-12-07"
EVENT_KINDS = {"fomc": ("Fed rate decision", 14, 0), "cpi": ("Inflation report (CPI)", 8, 30),
               "jobs": ("Jobs report", 8, 30)}


def _nth_sunday(year: int, month: int, n: int) -> date:
    d = date(year, month, 1)
    return d + timedelta(days=(6 - d.weekday()) % 7 + 7 * (n - 1))


def new_york_offset(day: date) -> int:
    """Hours to ADD to New York local time to get UTC on `day` (US rule since 2007: summer time from the second
    Sunday of March to the first Sunday of November). Kept here so the file needs no time-zone database."""
    return 4 if _nth_sunday(day.year, 3, 2) <= day < _nth_sunday(day.year, 11, 1) else 5


def event_time_utc(day: str, kind: str) -> datetime:
    d = date.fromisoformat(day)
    _name, hh, mm = EVENT_KINDS[kind]
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=timezone.utc) + timedelta(hours=new_york_offset(d))


def calendar_events(kinds: Iterable[str] = ("fomc", "cpi", "jobs")) -> List[dict]:
    """Every scheduled event, oldest first: {kind, title, day, at (ISO UTC)}."""
    src = {"fomc": FOMC_DECISIONS, "cpi": CPI_RELEASES, "jobs": JOBS_RELEASES}
    out = []
    for kind in kinds:
        for day in src.get(kind, ()):
            out.append({"kind": kind, "title": EVENT_KINDS[kind][0], "day": day,
                        "at": event_time_utc(day, kind).isoformat()})
    out.sort(key=lambda e: e["at"])
    return out


def upcoming_events(now: Optional[datetime] = None, days: int = 45,
                    kinds: Iterable[str] = ("fomc", "cpi", "jobs")) -> List[dict]:
    now = _utc(now)
    end = now + timedelta(days=days)
    return [e for e in calendar_events(kinds) if now - timedelta(hours=6) <= _iso(e["at"]) <= end]


def calendar_end() -> str:
    return max(FOMC_DECISIONS[-1], CPI_RELEASES[-1], JOBS_RELEASES[-1])


# ------------------------------------------------------------------------------------------- the Event guard
GUARD_FILE = os.path.join("data", "owner", "event_guard.json")
GUARD_WORD = "GUARD"                 # what the owner types in the app to switch the guard ON
GUARD_DEFAULTS = {
    # Zapp: no new buys from `before_hours` before a scheduled Fed decision or CPI release to `after_hours` after.
    "Zapp": {"enabled": False, "kinds": ["fomc", "cpi"], "before_hours": 6, "after_hours": 6},
    # Meowth: the automatic monthly rebalance does not start on a Fed decision day; it runs the next trading day.
    "Meowth": {"enabled": False, "kinds": ["fomc"], "before_hours": 0, "after_hours": 0},
}


def guard_path(home: str) -> str:
    return os.path.join(home, GUARD_FILE)


def read_event_guard(home: str, agent: str) -> dict:
    """The owner's Event guard setting. Missing or unreadable = OFF with the defaults (never ON by accident)."""
    cfg = dict(GUARD_DEFAULTS[agent])
    try:
        with open(guard_path(home), encoding="utf-8-sig") as f:
            d = json.load(f)
        if not isinstance(d, dict) or d.get("set_by") != "owner-app":
            return cfg
        cfg["enabled"] = d.get("enabled") is True
        for k in ("before_hours", "after_hours"):
            v = d.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 48:
                cfg[k] = float(v)
        kinds = d.get("kinds")
        if isinstance(kinds, list) and kinds and all(k in ("fomc", "cpi", "jobs") for k in kinds):
            cfg["kinds"] = list(kinds)
        cfg["changed"] = d.get("changed")
    except (OSError, ValueError, TypeError):
        pass
    return cfg


def set_event_guard(home: str, agent: str, on: bool, typed: str = "", **numbers: float) -> str:
    """The ONLY writer of the guard file: called by the owner's switch in the agent's own app. Switching ON needs
    the typed word GUARD_WORD; OFF needs nothing (turning a brake off back to 'as before' is always allowed)."""
    if on and (typed or "").strip().upper() != GUARD_WORD:
        raise ValueError(f"Type {GUARD_WORD} to switch the Event guard on.")
    path = guard_path(home)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    old = None
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8-sig") as f:
                old = json.load(f)
        except (OSError, ValueError):
            old = None
    cfg = read_event_guard(home, agent)
    d = {"enabled": bool(on), "kinds": cfg["kinds"], "before_hours": cfg["before_hours"],
         "after_hours": cfg["after_hours"], "set_by": "owner-app", "changed": _now_iso(),
         "history": ((old or {}).get("history") or [])[-49:] if isinstance(old, dict) else []}
    for k in ("before_hours", "after_hours"):
        if k in numbers and isinstance(numbers[k], (int, float)) and 0 <= numbers[k] <= 48:
            d[k] = float(numbers[k])
    d["history"].append({"at": d["changed"], "enabled": d["enabled"]})
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2)
    os.replace(tmp, path)
    return "Event guard ON." if on else "Event guard OFF."


def guard_event_now(now: Optional[datetime], cfg: dict) -> Optional[dict]:
    """Zapp's rule: the scheduled event whose window [at - before_hours, at + after_hours] contains `now`, else
    None. Returns None when the guard is OFF."""
    if not cfg or cfg.get("enabled") is not True:
        return None
    now = _utc(now)
    before = timedelta(hours=float(cfg.get("before_hours", 0)))
    after = timedelta(hours=float(cfg.get("after_hours", 0)))
    for e in calendar_events(cfg.get("kinds") or ()):
        at = _iso(e["at"])
        if at - before <= now <= at + after:
            return dict(e, until=(at + after).isoformat())
    return None


def is_fomc_day(day: date) -> bool:
    return day.isoformat() in FOMC_DECISIONS


def guard_skips_rebalance_today(new_york_day: date, cfg: dict) -> bool:
    """Meowth's rule: with the guard ON, the automatic monthly rebalance does not start on a Fed decision day
    (New York date). The month stays open, so it runs on the next trading day inside the usual window."""
    return bool(cfg and cfg.get("enabled") is True and "fomc" in (cfg.get("kinds") or ()) and is_fomc_day(new_york_day))


# ------------------------------------------------------------------------------------------- reading feeds
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def clean_text(s: Any, limit: int = 300) -> str:
    s = html.unescape(_TAG.sub(" ", str(s or "")))
    s = _WS.sub(" ", s).strip()
    return s[:limit]


def _parse_date(s: str) -> Optional[datetime]:
    s = (s or "").strip()
    if not s:
        return None
    try:
        d = parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        d = None
    if d is None:
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc)


def parse_feed(data: bytes, feed_id: str, source: str) -> List[dict]:
    """RSS 2.0 or Atom bytes -> items {title, link, summary, published, feed, source}. Documents that declare
    entities are refused (no entity expansion from strangers)."""
    if b"<!ENTITY" in data[:20000].upper():
        raise ValueError("feed declares XML entities; refused")
    root = ET.fromstring(data)
    atom = "{http://www.w3.org/2005/Atom}"
    nodes = root.findall(".//item") or root.findall(f".//{atom}entry")
    out = []
    for n in nodes[:60]:
        title = clean_text(n.findtext("title") or n.findtext(f"{atom}title"), 220)
        link = (n.findtext("link") or "").strip()
        if not link:
            el = n.find(f"{atom}link")
            link = (el.get("href") if el is not None else "") or ""
        summary = clean_text(n.findtext("description") or n.findtext(f"{atom}summary"), 400)
        pub = _parse_date(n.findtext("pubDate") or n.findtext(f"{atom}updated") or n.findtext(f"{atom}published")
                          or n.findtext("{http://purl.org/dc/elements/1.1/}date") or "")
        if not title:
            continue
        if link and not link.startswith(("https://", "http://")):
            link = ""
        if pub and pub > datetime.now(timezone.utc) + timedelta(hours=6):
            pub = None                      # a date in the future is a feed error; use the time it was seen
        out.append({"title": title, "link": link[:400], "summary": summary,
                    "published": pub.isoformat() if pub else None, "feed": feed_id, "source": source})
    return out


def http_get(url: str, timeout: float = TIMEOUT_SECONDS) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/rss+xml, application/xml, text/xml, */*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:     # noqa: S310 - fixed https URLs only
        return r.read(MAX_BYTES)


# ------------------------------------------------------------------------------------------- tagging
def _phrase_re(words: Iterable[str]) -> re.Pattern:
    return re.compile(r"(?<![a-z0-9])(" + "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
                      + r")(?![a-z0-9])")


_TOPIC_RE = {k: _phrase_re(v[1]) for k, v in TOPICS.items()}
_BIG_RE = _phrase_re(BIG_WORDS)


def symbol_mentions(text: str, symbols: Iterable[str]) -> List[str]:
    """Symbols named in `text`: an upper-case ticker as its own word (not for tickers that are English words or
    shorter than 3 letters), or the coin's name."""
    found = []
    low = text.lower()
    for sym in symbols:
        s = str(sym).upper().split("-")[0].strip()
        if not s:
            continue
        hit = False
        if len(s) >= 3 and s not in TICKER_WORDS and re.search(r"(?<![A-Za-z0-9$])\$?" + re.escape(s)
                                                              + r"(?![A-Za-z0-9])", text):
            hit = True
        name = COIN_NAMES.get(s)
        if not hit and name and re.search(r"(?<![a-z0-9])" + re.escape(name) + r"(?![a-z0-9])", low):
            hit = True
        if hit and s not in found:
            found.append(s)
    return found


def tag_item(item: dict, agent: str, holdings: Iterable[str] = (), watch: Iterable[str] = (),
             now: Optional[datetime] = None) -> dict:
    """Adds topics, holdings, watch, score (0-100), level (high/medium/low) and why (the rules that fired)."""
    now = _utc(now)
    text = f"{item.get('title', '')}. {item.get('summary', '')}"
    low = text.lower()
    points = TOPIC_POINTS.get(agent, TOPIC_POINTS["Meowth"])
    topics = [k for k, rx in _TOPIC_RE.items() if rx.search(low)]
    score, why = 0, []
    feed = FEEDS.get(item.get("feed") or "")
    if feed and feed[2]:
        score += OFFICIAL_POINTS
        why.append(f"official source +{OFFICIAL_POINTS}")
    best = max((points.get(t, 0) for t in topics), default=0)
    if best:
        top = max(topics, key=lambda t: points.get(t, 0))
        score += best
        why.append(f"{TOPICS[top][0]} +{best}")
    held = symbol_mentions(text, holdings)
    seen = [s for s in symbol_mentions(text, watch) if s not in held]
    # A per-symbol feed (Yahoo) is often about the market in general, so only the text itself counts as naming
    # a holding; the feed's symbol is kept as "about" for the apps, with no points.
    if held:
        score += HOLDING_POINTS
        why.append(f"names {', '.join(held[:3])} (held) +{HOLDING_POINTS}")
    elif seen:
        score += WATCH_POINTS
        why.append(f"names {', '.join(seen[:3])} (tradable) +{WATCH_POINTS}")
    m = _BIG_RE.search(low)
    if m:
        score += BIG_POINTS
        why.append(f'"{m.group(1)}" +{BIG_POINTS}')
    pub = _iso(item.get("published")) if item.get("published") else None
    if pub and now - pub > timedelta(hours=48):
        score -= OLD_PENALTY
        why.append(f"older than 2 days -{OLD_PENALTY}")
    score = max(0, min(100, score))
    out = dict(item)
    out.update(topics=topics, holdings=held, watch=seen, score=score,
               level="high" if score >= HIGH else "medium" if score >= MEDIUM else "low", why=why)
    return out


def item_id(item: dict) -> str:
    key = (item.get("link") or "").split("?")[0].lower() or item.get("title", "").lower()
    return hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:16]


def _title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", title.lower())[:80]


# ------------------------------------------------------------------------------------------- the store
class NewsStore:
    """<home>/data/news/: news.json (what the apps read) and posted.json (what went to Discord)."""

    def __init__(self, home: str) -> None:
        self.folder = os.path.join(home, "data", "news")
        self.path = os.path.join(self.folder, "news.json")
        self.posted_path = os.path.join(self.folder, "posted.json")

    def load(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def save(self, state: dict) -> None:
        os.makedirs(self.folder, exist_ok=True)
        tmp = f"{self.path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=1, ensure_ascii=False)
        os.replace(tmp, self.path)

    def load_posted(self) -> dict:
        try:
            with open(self.posted_path, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_posted(self, d: dict) -> None:
        os.makedirs(self.folder, exist_ok=True)
        tmp = f"{self.posted_path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=1)
        os.replace(tmp, self.posted_path)


def merge_items(old: List[dict], new: List[dict], now: Optional[datetime] = None) -> List[dict]:
    """Deduplicate by link (and by identical title), keep the first time an item was seen, drop items older than
    KEEP_DAYS days, keep at most MAX_ITEMS (newest first)."""
    now = _utc(now)
    by_id: Dict[str, dict] = {}
    titles: Dict[str, str] = {}
    for it in list(old) + list(new):
        if not isinstance(it, dict) or not it.get("title"):
            continue
        iid = it.get("id") or item_id(it)
        tk = _title_key(it["title"])
        if iid in by_id or (tk and tk in titles):
            keep = by_id.get(iid) or by_id.get(titles.get(tk, ""))
            if keep is not None and it.get("score", 0) > keep.get("score", 0):
                seen = keep.get("seen")
                keep.update({k: v for k, v in it.items() if k not in ("id", "seen")})
                keep["seen"] = seen
            continue
        it = dict(it, id=iid)
        it.setdefault("seen", now.isoformat())
        by_id[iid] = it
        if tk:
            titles[tk] = iid
    cutoff = now - timedelta(days=KEEP_DAYS)
    items = [it for it in by_id.values() if _iso(it.get("published") or it["seen"]) >= cutoff]
    items.sort(key=lambda it: it.get("published") or it["seen"], reverse=True)
    return items[:MAX_ITEMS]


def top_items(items: List[dict], n: int = TOP_ITEMS, now: Optional[datetime] = None) -> List[dict]:
    """The items the apps show: last 3 days, highest score first, then newest."""
    now = _utc(now)
    recent = [it for it in items if _iso(it.get("published") or it.get("seen")) >= now - timedelta(days=3)]
    recent.sort(key=lambda it: (it.get("score", 0), it.get("published") or it.get("seen") or ""), reverse=True)
    return recent[:n]


# ------------------------------------------------------------------------------------------- plain words
def local_when(at_iso: str) -> str:
    """'Wed Dec 9, 11:00 AM' in this PC's own time zone."""
    d = _iso(at_iso).astimezone()
    return d.strftime("%a %b ") + str(d.day) + ", " + d.strftime("%I:%M %p").lstrip("0")


def guard_words(agent: str, cfg: dict) -> str:
    if agent == "Zapp":
        if cfg.get("enabled"):
            return (f"Event guard is ON: Zapp makes no new buys from {cfg['before_hours']:g} h before to "
                    f"{cfg['after_hours']:g} h after a Fed decision or CPI report. Sells and stops still work.")
        return "Event guard is OFF, so Zapp trades as usual."
    if cfg.get("enabled"):
        return ("Event guard is ON: if the monthly rebalance falls on a Fed decision day, it waits until the next "
                "trading day. Sells and stops are never held back.")
    return "Event guard is OFF, so Meowth rebalances as usual."


def suggestion(agent: str, items: List[dict], events: List[dict], cfg: dict,
               now: Optional[datetime] = None) -> str:
    """One plain line: what (if anything) the news suggests right now. Advice only; nothing changes by itself."""
    now = _utc(now)
    soon = [e for e in events if e["kind"] in ("fomc", "cpi") and now - timedelta(hours=2) <= _iso(e["at"])
            <= now + timedelta(hours=SOON_HOURS)]
    if soon:
        e = soon[0]
        return (f"{e['title']} on {local_when(e['at'])} (your time). Prices often swing around it. "
                + guard_words(agent, cfg))
    hot = [it for it in items if it.get("level") == "high" and it.get("holdings")
           and _iso(it.get("published") or it.get("seen")) >= now - timedelta(hours=24)]
    if hot:
        it = hot[0]
        return (f"Big headline about {', '.join(it['holdings'][:2])}, which {agent} holds: \"{it['title'][:90]}\". "
                "Nothing changes by itself; have a look if you want.")
    nxt = [e for e in events if e["kind"] in ("fomc", "cpi") and _iso(e["at"]) > now]
    tail = f" Next: {nxt[0]['title']} on {local_when(nxt[0]['at'])}." if nxt else ""
    return "Nothing urgent in the news for " + agent + "." + tail + " " + guard_words(agent, cfg)


def alert_text(agent: str, it: dict) -> str:
    who = f" (names {', '.join(it['holdings'][:3])}, which {agent} holds)" if it.get("holdings") else ""
    line = f"📰 News{who}: {it['title']}"
    if it.get("meaning"):
        line += f"\n{it['meaning']}"
    if it.get("link"):
        line += f"\n<{it['link']}>"
    return line[:1800]


def pick_alerts(items: List[dict], posted: dict, now: Optional[datetime] = None) -> List[dict]:
    """High items from the last 6 hours not yet posted, within ALERTS_PER_DAY a day and ALERT_MIN_GAP_SECONDS
    apart. Returns at most one item per call."""
    now = _utc(now)
    day = now.date().isoformat()
    if posted.get("day") != day:
        posted.clear()
        posted.update(day=day, count=0, ids=posted.get("ids", [])[-200:] if isinstance(posted.get("ids"), list)
                      else [])
    if posted.get("count", 0) >= ALERTS_PER_DAY:
        return []
    last = posted.get("last")
    if last and now - _iso(last) < timedelta(seconds=ALERT_MIN_GAP_SECONDS):
        return []
    done = set(posted.get("ids") or [])
    for it in items:
        if it.get("level") != "high" or it.get("id") in done:
            continue
        if _iso(it.get("published") or it.get("seen")) < now - timedelta(hours=6):
            continue
        return [it]
    return []


def weekly_lines(home: str, agent: str, now: Optional[datetime] = None, n: int = 5) -> List[str]:
    """For the weekly report: the week's top news and what is scheduled next week."""
    now = _utc(now)
    st = NewsStore(home).load()
    items = [it for it in st.get("all", []) if _iso(it.get("published") or it.get("seen"))
             >= now - timedelta(days=7)]
    items.sort(key=lambda it: it.get("score", 0), reverse=True)
    out = ["News this week (read-only; it never changed a trade):"]
    if not st:
        return out + ["- The news check has not run yet."]
    for it in items[:n]:
        tag = f" [{', '.join(it['holdings'][:2])}]" if it.get("holdings") else ""
        out.append(f"- {it['title'][:110]}{tag}")
    if not items:
        out.append("- No headlines were saved this week.")
    nxt = upcoming_events(now, days=7, kinds=("fomc", "cpi", "jobs"))
    if nxt:
        out.append("Coming up: " + "; ".join(f"{e['title']} {local_when(e['at'])}" for e in nxt[:4]))
    return out


# ------------------------------------------------------------------------------------------- the desk
class NewsDesk:
    """One per agent. `symbols()` returns (holdings, watch) as lists of symbols (BTC, SPY, ...).
    `post(text)` (optional) sends one Discord message; `summarize(item)` (optional) returns one or two
    plain sentences or None. All callbacks run in the news thread; their errors are logged and ignored."""

    def __init__(self, home: str, agent: str, symbols: Callable[[], tuple], post: Optional[Callable] = None,
                 summarize: Optional[Callable[[dict], Optional[str]]] = None, fetch: Callable = http_get,
                 interval: float = INTERVAL_SECONDS, version: str = "") -> None:
        self.home, self.agent, self.symbols, self.post = home, agent, symbols, post
        self.summarize, self.fetch, self.interval, self.version = summarize, fetch, interval, version
        self.store = NewsStore(home)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._summaries: Dict[str, int] = {}

    # -- one pass (also used by tests and by "check now")
    def run_once(self, now: Optional[datetime] = None) -> dict:
        now = _utc(now)
        try:
            holdings, watch = self.symbols()
        except Exception as e:      # noqa: BLE001 - never let a symbol lookup stop the news
            logging.warning(f"News: could not read holdings ({type(e).__name__}: {e}).")
            holdings, watch = [], []
        holdings = [str(s).upper().split("-")[0] for s in holdings or []]
        watch = [str(s).upper().split("-")[0] for s in watch or []]
        feeds, fresh = [], []
        for fid in AGENT_FEEDS.get(self.agent, []):
            name, url, _official, _kind = FEEDS[fid]
            fresh += self._read(fid, name, url, feeds)
        for sym in self._yahoo_symbols(holdings):
            ysym = f"{sym}-USD" if self.agent == "Zapp" else sym
            fresh += self._read(f"yahoo_{sym}", f"Yahoo Finance ({sym})", YAHOO.format(symbol=ysym), feeds, sym)
        tagged = [tag_item(it, self.agent, holdings, watch, now) for it in fresh]
        old = self.store.load()
        items = merge_items(old.get("all", []), tagged, now)
        self._add_meanings(items, now)
        cfg = read_event_guard(self.home, self.agent)
        events = upcoming_events(now, days=45)
        ok = sum(1 for f in feeds if f["ok"])
        state = {
            "agent": self.agent, "version": self.version, "newsdesk_revision": REVISION,
            "last_checked": now.isoformat(),
            "last_ok": now.isoformat() if ok else old.get("last_ok"),
            "feeds": feeds, "feeds_ok": ok, "feeds_total": len(feeds),
            "holdings": holdings, "top": top_items(items, now=now), "all": items,
            "upcoming": events, "calendar_checked": CALENDAR_CHECKED, "calendar_end": calendar_end(),
            "guard": {k: cfg[k] for k in ("enabled", "kinds", "before_hours", "after_hours")},
            "guard_words": guard_words(self.agent, cfg),
            "suggestion": suggestion(self.agent, items, events, cfg, now),
        }
        self.store.save(state)
        self._maybe_post(items, now)
        return state

    def _read(self, fid: str, name: str, url: str, feeds: List[dict], for_symbol: str = "") -> List[dict]:
        t = time.monotonic()
        try:
            items = parse_feed(self.fetch(url), fid, name)
            for it in items:
                if for_symbol:
                    it["for_symbol"] = for_symbol
            feeds.append({"id": fid, "name": name, "ok": True, "items": len(items),
                          "seconds": round(time.monotonic() - t, 2)})
            return items
        except Exception as e:      # noqa: BLE001 - a broken feed is reported, never raised
            feeds.append({"id": fid, "name": name, "ok": False, "error": f"{type(e).__name__}: {str(e)[:120]}"})
            return []

    def _yahoo_symbols(self, holdings: List[str]) -> List[str]:
        n = AGENT_YAHOO_MAX.get(self.agent, 0)
        base = holdings[:n] if holdings else (["BTC", "ETH"] if self.agent == "Zapp" else ["SPY"])
        return [s for s in base if re.fullmatch(r"[A-Z0-9.]{1,10}", s)][:n]

    def _add_meanings(self, items: List[dict], now: datetime) -> None:
        if self.summarize is None:
            return
        day = now.date().isoformat()
        used = self._summaries.get(day, 0)
        for it in items:
            if used >= SUMMARIES_PER_DAY:
                break
            if it.get("level") != "high" or it.get("meaning") or it.get("meaning_tried"):
                continue
            if _iso(it.get("published") or it.get("seen")) < now - timedelta(hours=12):
                continue
            it["meaning_tried"] = True
            used += 1
            try:
                text = self.summarize(it)
                if text:
                    it["meaning"] = clean_text(text, 320)
            except Exception as e:  # noqa: BLE001 - the plain-English line is optional
                logging.info(f"News: no summary ({type(e).__name__}).")
        self._summaries = {day: used}

    def _maybe_post(self, items: List[dict], now: datetime) -> None:
        if self.post is None:
            return
        posted = self.store.load_posted()
        for it in pick_alerts(items, posted, now):
            try:
                self.post(alert_text(self.agent, it))
            except Exception as e:  # noqa: BLE001
                logging.warning(f"News: Discord post failed ({type(e).__name__}).")
                return
            posted["count"] = posted.get("count", 0) + 1
            posted["last"] = now.isoformat()
            posted.setdefault("ids", []).append(it["id"])
        self.store.save_posted(posted)

    # -- the background thread
    def start(self) -> "NewsDesk":
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._loop, name=f"{self.agent}-news", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        if self._stop.wait(FIRST_DELAY_SECONDS):
            return
        while not self._stop.is_set():
            try:
                st = self.run_once()
                logging.info(f"News checked: {st['feeds_ok']}/{st['feeds_total']} feeds, "
                             f"{len(st['top'])} recent items.")
            except Exception as e:  # noqa: BLE001 - news must never take the agent down
                logging.warning(f"News check failed ({type(e).__name__}: {e}).")
            if self._stop.wait(self.interval):
                return


def start_safely(**kwargs: Any) -> Optional[NewsDesk]:
    """Start a NewsDesk; on any error log it and return None (the agent runs on without news)."""
    try:
        return NewsDesk(**kwargs).start()
    except Exception as e:  # noqa: BLE001
        logging.warning(f"News check not started ({type(e).__name__}: {e}).")
        return None


def read_state(home: str) -> dict:
    """What the apps show (read-only)."""
    return NewsStore(home).load()


# ------------------------------------------------------------------------------------------- helpers
def _utc(now: Optional[datetime]) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    return now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)


def _iso(s: Any) -> datetime:
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return datetime(1970, 1, 1, tzinfo=timezone.utc)
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
