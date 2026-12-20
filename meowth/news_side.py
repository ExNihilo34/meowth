"""1.10.0: Meowth's side of the shared news desk (newsdesk.py, one identical file in Meowth and Zapp).

- NewsSide.start(): the news thread (every 30 min, its own daemon thread, never inside the trading loop; any
  failure is logged and ignored). Holdings come from a small list the main loop refreshes (update_symbols, at
  most every 10 minutes, from the ledger it already uses), so the news thread never touches the ledger.
- The optional "what this means for me" line uses Meowth's own chat model with its spending meter (at most
  newsdesk.SUMMARIES_PER_DAY a day, only for high-importance items, only while the meter allows a call). No key
  or no budget: there is simply no such line.
- Discord: at most a few high-importance headlines a day, through the same notice route as Meowth's other
  notices (#meowth).
- The Event guard lives in runner.Loop._event_guard_holds and is OFF unless the owner switched it on in the
  Meowth window (News tab), which is the only place that writes data/owner/event_guard.json.
"""
from __future__ import annotations

import logging
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable

from . import newsdesk

log = logging.getLogger(__name__)
AGENT = "Meowth"
REFRESH_SECONDS = 600
SUMMARY_SYSTEM = ("You explain one market headline to a non-expert who owns a small automatic index-fund "
                  "portfolio run by a monthly momentum rule. In one or two short, plain sentences say what it could "
                  "mean for him. No advice to buy or sell, no predictions stated as fact. If it hardly matters, say so.")


class NewsSide:
    def __init__(self, runtime: Any, fleet: Any = None, notify: Callable[[str], None] | None = None) -> None:
        self.runtime, self.fleet, self.notify = runtime, fleet, notify
        self.home = str(runtime.paths.home)
        self._lock = threading.Lock()
        self._holdings: list[str] = []
        self._watch: list[str] = list(getattr(runtime.cfg, "fund_symbols", lambda: ())())[:80]
        self._next = 0.0
        self.desk: newsdesk.NewsDesk | None = None

    # -- called by the main loop (its own thread)
    def update_symbols(self, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if now < self._next:
            return
        self._next = now + REFRESH_SECONDS
        try:
            positions = self.runtime.ledger.positions()
            held = sorted(positions, key=lambda s: -float(positions[s].get("cost_basis_usd") or 0.0))
            with self._lock:
                self._holdings = [str(s).upper() for s in held]
        except Exception as exc:  # noqa: BLE001 - never let news trouble the loop
            log.info("News: holdings not refreshed (%s)", type(exc).__name__)

    def symbols(self) -> tuple[list[str], list[str]]:
        with self._lock:
            held = list(self._holdings)
        return held, [w for w in self._watch if w not in held]

    def summarize(self, item: dict) -> str | None:
        fleet = self.fleet
        model = getattr(fleet, "model", None)
        meter = getattr(fleet, "meter", None)
        if model is None or meter is None or not meter.allow():
            return None
        prompt = (f"Headline: {item.get('title', '')}\nSource: {item.get('source', '')}\n"
                  f"Funds held: {', '.join(item.get('holdings') or []) or 'none named'}")
        record = getattr(fleet, "_record", None) or meter.record  # the fleet's own counter: Meowth's and the shared budget
        try:
            res = model(SUMMARY_SYSTEM, [{"role": "user", "content": prompt}])
        except Exception:
            record(0, 0)
            raise
        record(getattr(res, "input_tokens", 0), getattr(res, "output_tokens", 0))
        return (res.text or "").strip() or None

    def post(self, text: str) -> None:
        if self.notify is not None:
            self.notify(text)

    def start(self) -> "NewsSide":
        if "pytest" in sys.modules:
            return self
        from . import __version__

        self.desk = newsdesk.start_safely(home=self.home, agent=AGENT, symbols=self.symbols,
                                          post=self.post if self.notify else None, summarize=self.summarize,
                                          version=__version__)
        return self


def _ago(iso: Any) -> str:
    if not iso:
        return "never"
    try:
        then = datetime.fromisoformat(str(iso))
        if then.tzinfo is None:
            then = then.replace(tzinfo=timezone.utc)
        s = (datetime.now(timezone.utc) - then).total_seconds()
    except ValueError:
        return "at an unknown time"
    return f"{max(0, int(s // 60))} min ago" if s < 3600 else f"{s / 3600:.1f} h ago"


def _link(url: Any) -> str:
    """An http(s) link in <...> (Discord shows no preview card), or '' for anything else."""
    url = str(url or "").strip()
    if not url.lower().startswith(("https://", "http://")) or any(c in url for c in " <>\n\r"):
        return ""
    return f"<{url[:300]}>"


def text_for_command(home: str, n: int = 5) -> str:
    """1.10.1: the read-only `!news` answer (#meowth and "@Meowth !news" in #break_room): what the news suggests,
    the top headlines with why each ranks and a link, and the Fed/CPI/jobs dates coming up in this PC's time.
    It only READS data/news/news.json; nothing here can change a setting or the Event guard."""
    st = newsdesk.read_state(home)
    if not st:
        return "📰 No news yet: the news check runs every 30 minutes while Meowth is running (first one about 90 s after a start)."
    lines = [f"📰 {newsdesk.clean_text(st.get('suggestion', ''), 400)}",
             f"Checked {_ago(st.get('last_checked'))} ({st.get('feeds_ok', 0)}/{st.get('feeds_total', 0)} sources)."]
    for it in (st.get("top") or [])[:n]:
        held = f" [{', '.join(it['holdings'][:2])}]" if it.get("holdings") else ""
        lines.append(f"• ({it.get('level', '?')}) {newsdesk.clean_text(it.get('title', ''), 120)}{held}")
        why = "; ".join(str(w) for w in (it.get("why") or [])[:3])
        tail = "  ".join(x for x in (f"why: {why}" if why else "", _link(it.get("link"))) if x)
        if tail:
            lines.append(f"   {tail}")
    ups = [e for e in (st.get("upcoming") or []) if e.get("kind") in ("fomc", "cpi", "jobs")][:3]
    if ups:
        lines.append("Coming up (your time): " + "; ".join(f"{e['title']} {newsdesk.local_when(e['at'])}" for e in ups))
    return "\n".join(lines)
