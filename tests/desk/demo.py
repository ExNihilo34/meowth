"""A made-up Meowth for the desktop window: invented funds and figures behind the real dashboard API on 127.0.0.1.

    python tests/desk/demo.py shots <folder> [width height percent]   pictures of every page, drawn off screen
    python tests/desk/demo.py serve <empty folder>                    keep it running, to try the window by hand

Nothing here reads a real home folder, a key or the network.
"""

from __future__ import annotations

import json
import math
import os
import sys
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meowth import newsdesk  # noqa: E402
from meowth.dashboard import DashboardApp, bind_server  # noqa: E402

TOKEN = "demo-key-for-made-up-data-only-000000000000"
HELD = {  # symbol: shares, average cost, price now
    "AAA": (4.2113, 212.40, 251.17), "BBB": (11.5, 88.10, 93.42), "CCC": (0.8842, 1120.0, 1077.35), "DDD": (27.031, 24.9, 26.88),
    "EEE": (6.0, 101.5, 101.5), "FFF": (3.35, 143.2, 131.09), "GGG": (15.2, 31.11, 35.6), "HHHH": (1.02, 402.7, 455.21),
}


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


class FakeLedger:
    def __init__(self, days: int = 64, entries: int = 180) -> None:
        now = datetime.now(timezone.utc)
        self.days = [date.today() - timedelta(days=days - 1 - n) for n in range(days)]
        kinds = ("order", "fill", "rebalance", "pot", "approval", "error", "deposit")
        texts = {
            "order": "Buy $58.29 of DDD sent to the broker", "fill": "Bought 2.1686 DDD at $26.88 ($58.29)",
            "rebalance": "This month's rebalance is finished: 8 holdings, nothing left to do", "pot": "The pot follows the account: $5,935.20",
            "approval": "Owner approved on the dashboard: buy GGG", "deposit": "Deposit of $100.00 recorded",
            "error": "Prices could not be read for 4 minutes. Meowth waited and tried again, and it answered on the third try; "
                     "no order was sent in between and nothing needs to be done about it now. " * 3,
        }
        self.rows = [{"ts": iso(now - timedelta(minutes=47 * n + 3)), "kind": kinds[(n * 5) % 7], "message": texts[kinds[(n * 5) % 7]],
                      "data": {}} for n in range(entries)]
        self.asked: list[tuple[str, str]] = []

    def activity(self, limit: int = 100, since: Any = None, kind: Any = None) -> list:
        return self.rows[:limit]

    def series(self, metric: str) -> list:
        mine = metric == "equity"
        out = []
        for n, day in enumerate(self.days):
            base = 5200 + n * (12 if mine else 9.5) + (130 if mine else 85) * math.sin(n / (5.1 if mine else 7.3)) + (100 if n >= 40 else 0)
            out.append([f"{day.isoformat()}T21:05:00+00:00", round(base, 2)])
        return out

    def summary(self, start: str, end: str) -> dict:
        self.asked.append((start, end))
        return {"start": start, "end": end, "fills": 9, "buys_usd": 1204.11, "sells_usd": 833.4, "fees_usd": 0.04, "dividends_usd": 6.18,
                "realized_pnl_usd": 41.27, "deposits_usd": 100.0, "withdrawals_usd": 0.0, "text": ""}

    def entries(self, limit: int = 5000) -> list:
        """A deposit, a buy for every holding, a second deposit, and one fund that came and went."""
        def at(day: int) -> str:
            return f"{self.days[min(day, len(self.days) - 1)].isoformat()}T18:00:00+00:00"

        def row(day: int, kind: str, key: str, amount: float, **more: Any) -> dict:
            return {"ts": at(day), "kind": kind, "id": key, "symbol": None, "side": None, "quantity": None, "price": None, "amount_usd": amount,
                    "fee_usd": 0.0, "realized_usd": 0.0, **more}

        out = [row(0, "deposit", "d0", 5200.0)]
        for number, (symbol, (shares, cost, _now)) in enumerate(HELD.items()):
            out.append(row(1 + number * 4, "fill", f"b{number}", round(shares * cost, 2), symbol=symbol, side="buy", quantity=shares, price=cost))
        out += [row(20, "fill", "z1", 300.0, symbol="ZZZ", side="buy", quantity=10.0, price=30.0),
                row(40, "deposit", "d1", 100.0), row(45, "dividend", "v1", 6.18, symbol="AAA"),
                row(48, "fill", "z2", 341.27, symbol="ZZZ", side="sell", quantity=10.0, price=34.127, realized_usd=41.27)]
        return sorted(out, key=lambda item: item["ts"])[-limit:]

    def log(self, kind: str, message: str, data: Any = None, **_k: Any) -> None:
        self.rows.insert(0, {"ts": iso(datetime.now(timezone.utc)), "kind": kind, "message": message, "data": data or {}})


class FakeApprovals:
    def __init__(self, count: int = 2, live: bool = True) -> None:
        now = datetime.now(timezone.utc)
        orders = [("buy", "HHHH", 412.5, "this month's pick: target 12.5% of the pot"), ("sell", "FFF", 439.15, "not among this month's top picks"),
                  ("buy", "AAA", 260.0, "new cash")]
        self.items = {f"demo{n}": {"id": f"demo{n}", "status": "pending", "created_at": iso(now - timedelta(minutes=12)),
                                   "expires_at": iso(now + timedelta(hours=17, minutes=n)),
                                   "order": {"side": s, "symbol": y, "notional_usd": a, "why": w, "mode": "live" if live else "practice"}}
                      for n, (s, y, a, w) in enumerate((orders * 9)[:count])}

    def pending(self) -> list:
        return [item for item in self.items.values() if item["status"] == "pending"]

    def get(self, key: str) -> dict:
        return self.items[key]

    def _decide(self, key: str, status: str) -> bool:
        if self.items[key]["status"] != "pending":
            return False
        self.items[key]["status"] = status
        return True

    def approve(self, key: str, by: str = "") -> bool:
        return self._decide(key, "approved")

    def deny(self, key: str, by: str = "") -> bool:
        return self._decide(key, "denied")


class FakeEngine:
    def __init__(self, home: Path, approvals: FakeApprovals, held: dict | None = None, **changes: Any) -> None:
        self.stop_file, self.halt, self.approvals = home / "STOP", False, approvals
        self.held, self.changes = HELD if held is None else held, changes

    def set_halt(self, _why: str, _by: str) -> bool:
        self.halt = True
        return True

    def lift_halt(self, _by: str) -> bool:
        self.halt = False
        return True

    def status(self) -> dict:
        now = datetime.now(timezone.utc)
        invested = sum(q * p for q, _c, p in self.held.values())
        cost = sum(q * c for q, c, _p in self.held.values())
        state = {
            "mode": "live", "cash_usd": 143.22, "invested_usd": invested, "equity_usd": invested + 143.22, "lifetime_income_usd": 88.02,
            "unrealized_pnl_usd": invested - cost, "prices": {s: v[2] for s, v in self.held.items()}, "prices_missing": [],
            "positions": {s: {"quantity": q, "avg_cost": c, "cost_basis_usd": q * c} for s, (q, c, _p) in self.held.items()},
            "pending_approvals": self.approvals.pending(), "stopped": self.stop_file.exists(), "halted": self.halt,
            "halt_reason": "Halt pressed in the window" if self.halt else "", "live_proof": True, "supervised_live": False,
            "money_limit": {"source": "buying_power", "explanation": "$5,790.00 (all of the account's own money)"}, "pot_cap_usd": 5790.0,
            "live_paused": False, "trading_paused": "", "open_orders": [], "needs_attention": False, "attention": [], "config_warnings": [],
            "notices": [], "version": "demo", "hands_free": {"ask_above_usd": 250.01, "month_cap_usd": None, "used_usd": 1204.11},
            "approval_window": {"open_now": False, "next_open": iso(now + timedelta(hours=13)), "good_until": iso(now + timedelta(hours=20))},
        }
        state.update(self.changes)
        for symbol in state["prices_missing"]:
            state["prices"].pop(symbol, None)
        return state


def news(home: Path) -> None:
    now = datetime.now(timezone.utc)
    items = [("high", "Example Corp HHHH raises its outlook for the year", ["HHHH"], "names something you hold"),
             ("medium", "Prices rose 0.2% last month, in line with forecasts", [], "inflation"),
             ("low", "A quiet session ahead of the holiday, with thin trading in most groups and few company reports expected", [], "")]
    top = [{"level": lv, "title": t, "holdings": h, "why": w, "source": "Example News", "published": iso(now - timedelta(hours=n + 1)),
            "link": f"https://example.com/{n}"} for n, (lv, t, h, w) in enumerate(items * 4)]
    newsdesk.NewsStore(str(home)).save({"top": top, "all": top, "last_checked": iso(now), "feeds": [{"id": "x", "name": "Example News", "ok": True}],
                                        "feeds_ok": 1, "feeds_total": 1, "holdings": ["HHHH"],
                                        "suggestion": "Nothing here calls for a change. Meowth follows its monthly rule."})


class Demo:
    """A home folder with a dashboard answering in this process."""

    def __init__(self, folder: Path, waiting: int = 2, held: dict | None = None, days: int = 64, sign_in_hours: float | None = 100,
                 **changes: Any) -> None:
        self.home = Path(folder) / "home"
        self.fleet = Path(folder) / "fleet"
        (self.home / "data").mkdir(parents=True, exist_ok=True)
        self.fleet.mkdir(exist_ok=True)
        live = changes.get("mode", "live") == "live"
        self.approvals = FakeApprovals(waiting, live)
        self.ledger = FakeLedger(days)
        self.engine = FakeEngine(self.home, self.approvals, held, **changes)
        if sign_in_hours is not None:
            saved = self.home / "data" / "mcp_auth.json"
            saved.write_text(json.dumps({"tokens": {"expires_in": 7 * 86400}}), encoding="utf-8")
            made = datetime.now().timestamp() - 7 * 86400 + sign_in_hours * 3600
            os.utime(saved, (made, made))
        self.server = bind_server(0)
        self.server.app = DashboardApp(self.engine, self.ledger, self.approvals, TOKEN, self.server.server_port)
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()
        self.connect()

    def connect(self) -> None:
        (self.home / "data" / "dashboard.json").write_text(json.dumps({"port": self.server.server_port}), encoding="utf-8")
        (self.home / "data" / "dashboard.token").write_text(TOKEN, encoding="utf-8")

    def vanish(self) -> None:
        (self.home / "data" / "dashboard.token").unlink(missing_ok=True)

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


PLAN = {"ok": True, "pot_usd": 5790.0, "notes": ["Held as they are (too new to judge): EEE"], "orders": [
    {"symbol": "FFF", "side": "sell", "notional_usd": 439.15, "current_usd": 439.15, "target_usd": 0.0, "needs_approval": True,
     "why": "not among this month's top picks, or below its 10-month average"},
    {"symbol": "HHHH", "side": "buy", "notional_usd": 259.4, "current_usd": 464.31, "target_usd": 723.75, "needs_approval": True,
     "why": "this month's pick: target 12.5% of the pot"},
    {"symbol": "CCC", "side": "sell", "notional_usd": 228.8, "current_usd": 952.6, "target_usd": 723.75, "needs_approval": False,
     "why": "trimmed to this month's target of 12.5% of the pot"}]}


def ranking() -> dict:
    """A made-up market of forty names, explained by the real code."""
    from meowth.ranking import explain

    names = [*HELD, *(f"X{chr(65 + n // 26)}{chr(65 + n % 26)}" for n in range(32))]
    closes = {name: [100 * (1 + 0.035 * math.sin(n * 1.7)) ** month * (1 + 0.03 * math.sin(month * n + n)) for month in range(14)]
              for n, name in enumerate(names)}
    closes["NEW"] = [20.0]
    told = explain(closes, 8, 10, wide={"groups": {"XAB": ["crypto"], "XAH": ["leveraged"], **{n: ["stocks"] for n in names[18:]}},
                                        "group_caps": {"crypto": 0.1, "leveraged": 0.0, "stocks": 0.5}, "symbol_caps": {"stocks": 0.05},
                                        "families": {"AAA": "f", "BBB": "f"}})
    return {**told, "missing": [], "core": {"symbol": "SPY", "weight": 0.2}}


def shots(out: Path, width: int = 1180, height: int = 760, percent: int = 100) -> None:
    import tempfile

    from PySide6.QtCore import Qt

    from meowth.desk import app as desk_app
    from meowth.desk import model

    out.mkdir(parents=True, exist_ok=True)
    qt = desk_app.make_app()
    tag = f"{width}x{height}_{percent}"
    cases: dict[str, dict] = {"normal": {"waiting": 0}, "busy": {"waiting": 3, "sign_in_hours": 20, "prices_missing": ["CCC"], "open_orders": [
        {"symbol": "GGG", "side": "buy", "notional_usd": 120.0, "state": "submitted", "waiting_for": "received by the broker, not filled yet"}]},
        "empty": {"waiting": 0, "held": {}, "days": 1, "mode": "practice", "money_limit": {}, "pot_cap_usd": 300.0},
        "halted": {"waiting": 0}, "off": {"waiting": 0}, "stale": {"waiting": 0}}
    for case, options in cases.items():
        with tempfile.TemporaryDirectory() as place:
            demo = Demo(Path(place), **options)
            if case != "empty":
                news(demo.home)
            if case == "off":
                demo.vanish()
            demo.engine.halt = case == "halted"
            desk = desk_app.Desk(demo.home, poll=False, fleet_folder=demo.fleet)
            desk.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            desk._text_size(percent, keep=False)
            desk.resize(width, height)
            desk.show()
            if case == "busy":  # last looked 18 days ago
                desk.isActiveWindow = lambda: True
                desk.prefs["looked"] = {"at": iso(datetime.now(timezone.utc) - timedelta(days=18)), "mode": "live", "value": 5718.40, "earned": 398.40}
            desk.render_snapshot(desk.read())
            if case == "stale":
                demo.vanish()
                desk.render_snapshot(desk.read())
            for page in model.PAGES if case in ("normal", "busy", "empty") else ("Overview", "Approvals"):
                desk.show_page(page)
                if page == "Plan" and case == "normal":
                    desk.pages["Plan"].answer({**PLAN, "ranking": ranking()}, "", datetime.now())
                    qt.processEvents()
                    desk.grab().save(str(out / f"{tag}_{case}_PlanOrders.png"))
                    desk.pages["Plan"].view("Ranking")
                if page == "Performance" and case == "normal":
                    desk.pages[page].view(True, 0.25)
                    qt.processEvents()
                    desk.grab().save(str(out / f"{tag}_{case}_PerformanceLong.png"))
                    end = datetime.now() + timedelta(seconds=60)
                    while not desk.pages[page].others.source.rows and datetime.now() < end:
                        qt.processEvents()
                    area = desk.pages[page].others.parentWidget()
                    while area is not None and not hasattr(area, "ensureWidgetVisible"):
                        area = area.parentWidget()
                    qt.processEvents()
                    area.verticalScrollBar().setValue(area.verticalScrollBar().maximum())
                    qt.processEvents()
                    desk.grab().save(str(out / f"{tag}_{case}_PerformanceOthers.png"))
                    desk.pages[page].view(False)
                if page == "Reports" and case == "normal":
                    desk.pages[page].view(True)
                    qt.processEvents()
                    desk.grab().save(str(out / f"{tag}_{case}_Statement.png"))
                    desk.pages[page].view(False)
                if page == "Holdings" and case == "normal":
                    desk.pages[page].table.selectRow(1)
                if page == "Reports":
                    for _n in range(60):
                        qt.processEvents()
                        threading.Event().wait(0.01)
                for _n in range(6):
                    qt.processEvents()
                desk.grab().save(str(out / f"{tag}_{case}_{page.replace(' ', '_')}.png"))
            desk.closing.set()
            desk.deleteLater()
            qt.processEvents()
            demo.close()


if __name__ == "__main__":
    os.environ.setdefault("DRY_RUN", "1")
    if len(sys.argv) >= 3 and sys.argv[1] == "shots":
        shots(Path(sys.argv[2]), *(int(n) for n in sys.argv[3:6]))
    elif len(sys.argv) == 3 and sys.argv[1] == "serve":
        made = Demo(Path(sys.argv[2]))
        news(made.home)
        print(f"Made-up Meowth is answering. Open the window with:  python -m meowth window --home \"{made.home}\"\nCtrl+C ends it.")
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            made.close()
    else:
        print(__doc__)
