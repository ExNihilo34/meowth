"""Acceptance tests for the live-mode gate (R27).

The contract names no separate function for the gate, so these tests observe it where the public
interface shows it: an Engine built with a RobinhoodBroker (over a fake tool function) reports the
effective mode in status()['mode'] and must not let any order reach place_equity_order unless
config mode is 'live', get_accounts reports agentic_allowed true for the account, and a LIVE_OK
file exists in the home folder.
"""
import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meowth.approvals import ApprovalStore  # noqa: E402
from meowth.broker import RobinhoodBroker  # noqa: E402
from meowth.config import Config  # noqa: E402
from meowth.engine import Engine  # noqa: E402
from meowth.ledger import Ledger  # noqa: E402

BASE = datetime(2026, 11, 2, 15, 0, 0, tzinfo=timezone.utc)
ACCOUNT = "ACC-TEST-0001"
ALLOW = ("AAA", "BBB", "CCC", "DDD")
PRICES = {"AAA": 50.0, "BBB": 25.0, "CCC": 10.0, "DDD": 20.0}
ALLOWED_TOOLS = {
    "get_accounts",
    "get_portfolio",
    "get_equity_positions",
    "get_equity_quotes",
    "get_equity_historicals",
    "get_equity_tradability",
    "review_equity_order",
    "place_equity_order",
    "get_equity_orders",
    "cancel_equity_order",
    "get_trade_approval_setting",
}


def ts(seconds=0):
    return (BASE + timedelta(seconds=seconds)).isoformat()


def rising(pct, n=14, base=100.0):
    return [base] * (n - 1) + [base * (1.0 + pct)]


CLOSES = {"AAA": rising(0.5), "BBB": rising(0.4), "CCC": rising(0.3), "DDD": rising(0.1)}


class FakeRobinhood:
    """Recording stand-in for the injected MCP tool-calling function (same shapes as test_acceptance_brokers.py)."""

    def __init__(self, account=ACCOUNT, agentic_allowed=True):
        self.account = account
        self.agentic_allowed = agentic_allowed
        self.calls = []
        self.orders = []

    def __call__(self, name, args=None):
        args = dict(args or {})
        self.calls.append((name, args))
        if name not in ALLOWED_TOOLS:
            raise RuntimeError("tool is not on the documented allow-list: " + str(name))
        return getattr(self, "_" + name)(args)

    def names(self):
        return [name for name, _ in self.calls]

    def _quote(self, symbol):
        price = PRICES.get(symbol, 50.0)
        return {
            "symbol": symbol,
            "last_trade_price": "%.2f" % price,
            "bid_price": "%.2f" % (price - 0.01),
            "ask_price": "%.2f" % (price + 0.01),
        }

    def _symbols(self, args):
        symbols = args.get("symbols") or args.get("symbol") or []
        if isinstance(symbols, str):
            symbols = [s for s in symbols.split(",") if s]
        return list(symbols)

    def _get_accounts(self, args):
        return {
            "accounts": [
                {"account_number": "OTHER-9999", "agentic_allowed": False, "type": "individual", "state": "active"},
                {"account_number": self.account, "agentic_allowed": self.agentic_allowed, "type": "individual", "state": "active"},
            ]
        }

    def _get_portfolio(self, args):
        return {"account_number": self.account, "equity": "1000.00", "cash": "1000.00", "buying_power": "1000.00", "market_value": "0.00"}

    def _get_equity_positions(self, args):
        return {"positions": []}

    def _get_equity_quotes(self, args):
        return {"quotes": [self._quote(s) for s in self._symbols(args)]}

    def _get_equity_historicals(self, args):
        return {"historicals": []}

    def _get_equity_tradability(self, args):
        return {"results": [{"symbol": s, "tradable": True, "fractional_tradable": True, "state": "active"} for s in self._symbols(args)]}

    def _get_trade_approval_setting(self, args):
        return {"trade_approval_required": False}

    def _review_equity_order(self, args):
        return {"quote": self._quote(args.get("symbol")), "order_checks": [], "alerts": [], "customer_approval_required": False}

    def _place_equity_order(self, args):
        price = PRICES.get(args.get("symbol"), 50.0)
        if args.get("dollar_amount") is not None:
            shares = float(args["dollar_amount"]) / price
        else:
            shares = float(args["quantity"])
        stamp = datetime.now(timezone.utc).isoformat()
        order = {
            "id": str(uuid.uuid5(uuid.NAMESPACE_URL, "fake-order-%d" % (len(self.orders) + 1))),
            "ref_id": args.get("ref_id"),
            "account_number": args.get("account_number"),
            "symbol": args.get("symbol"),
            "side": args.get("side"),
            "type": args.get("type"),
            "market_hours": args.get("market_hours"),
            "state": "filled",
            "quantity": "%.6f" % shares,
            "cumulative_quantity": "%.6f" % shares,
            "average_price": "%.2f" % price,
            "price": "%.2f" % price,
            "dollar_amount": args.get("dollar_amount"),
            "executed_notional": "%.2f" % (shares * price),
            "fees": "0.00",
            "placed_agent": "agentic",
            "created_at": stamp,
            "updated_at": stamp,
        }
        self.orders.append(order)
        return dict(order)

    def _get_equity_orders(self, args):
        return {"orders": [dict(o) for o in reversed(self.orders)], "next": None}

    def _cancel_equity_order(self, args):
        return {"cancelled": True}


def build(tmp_path, mode, agentic_allowed, live_ok):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    if live_ok:
        (home / "LIVE_OK").write_text("ok", encoding="utf-8")
    cfg = Config(
        mode=mode,
        allowlist=ALLOW,
        top_n=3,
        pot_cap_usd=300.0,
        max_order_usd=150.0,
        approval_threshold_usd=1000000.0,
    )
    cfg.validate()
    ledger = Ledger(tmp_path / "ledger.db")
    ledger.record_deposit(1000.0, "seed-deposit", ts=ts(-5 * 86400))
    fake = FakeRobinhood(agentic_allowed=agentic_allowed)
    broker = RobinhoodBroker(call_tool=fake, account_number=ACCOUNT, ledger=ledger)
    engine = Engine(
        cfg=cfg,
        ledger=ledger,
        broker=broker,
        approvals=ApprovalStore(tmp_path / "approvals.db"),
        month_end_closes=lambda: {symbol: list(series) for symbol, series in CLOSES.items()},
        quote=lambda symbol: PRICES[symbol],
        home=home,
        dry_run=False,
    )
    return SimpleNamespace(engine=engine, fake=fake, ledger=ledger, home=home)


@pytest.fixture(autouse=True)
def no_dry_run_environment(monkeypatch):
    """Without the dry-run switches only the live gate stands between the engine and the fake broker."""
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)


def assert_stays_in_practice(world):
    assert world.engine.status()["mode"] == "practice"
    world.engine.rebalance(now=ts(0))
    assert "place_equity_order" not in world.fake.names()
    assert world.engine.status()["mode"] == "practice"
    assert set(world.fake.names()) <= ALLOWED_TOOLS


def test_r27_live_refused_without_live_ok_file(tmp_path):
    """R27: mode 'live' and an agentic account are not enough without the LIVE_OK file."""
    assert_stays_in_practice(build(tmp_path, mode="live", agentic_allowed=True, live_ok=False))


def test_r27_live_refused_when_account_is_not_agentic(tmp_path):
    """R27: live mode is refused when get_accounts reports agentic_allowed false for the account."""
    assert_stays_in_practice(build(tmp_path, mode="live", agentic_allowed=False, live_ok=True))


def test_r27_practice_config_stays_practice_even_with_live_ok(tmp_path):
    """R27: with config mode 'practice' the LIVE_OK file and an agentic account change nothing."""
    assert_stays_in_practice(build(tmp_path, mode="practice", agentic_allowed=True, live_ok=True))


def test_r27_live_starts_when_all_three_conditions_hold(tmp_path):
    """R27: mode 'live' + agentic_allowed true + LIVE_OK file gives live mode."""
    world = build(tmp_path, mode="live", agentic_allowed=True, live_ok=True)
    assert world.engine.status()["mode"] == "live"
    assert "get_accounts" in world.fake.names()


def test_r27_cli_stays_in_practice_mode_when_only_live_ok_exists(tmp_path):
    """R27: a home folder with LIVE_OK but no live config and no broker stays in practice mode."""
    home = tmp_path / "home"
    home.mkdir()
    (home / "LIVE_OK").write_text("ok", encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(PROJECT_ROOT)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    env["DRY_RUN"] = "1"
    env["TRIUMVIRATE_SANDBOX"] = "1"
    for name in ("DISCORD_BOT_TOKEN", "MEOWTH_DISCORD_CHANNEL_ID", "MEOWTH_OWNER_USER_ID"):
        env.pop(name, None)
    result = subprocess.run(
        [sys.executable, "-m", "meowth", "status", "--home", str(home)],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=str(PROJECT_ROOT),
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert "practice" in result.stdout.lower()
