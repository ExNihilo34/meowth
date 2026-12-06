"""Shared fixtures. Tests use tmp_path only, never the network and never a .env file."""

from __future__ import annotations

import pytest

from meowth.approvals import ApprovalStore
from meowth.broker import PaperBroker
from meowth.config import Config
from meowth.engine import Engine
from meowth.ledger import Ledger

SYMBOLS = ("AAA", "BBB", "CCC", "DDD")
PRICES = {"AAA": 100.0, "BBB": 50.0, "CCC": 20.0, "DDD": 10.0, "SPY": 400.0}


def rising(last: float, months: int = 14, step: float = 0.02) -> list[float]:
    """A steadily rising month-end series ending at `last`."""
    return [last / (1 + step) ** (months - 1 - i) for i in range(months)]


def falling(last: float, months: int = 14, step: float = 0.02) -> list[float]:
    return [last * (1 + step) ** (months - 1 - i) for i in range(months)]


def default_closes() -> dict[str, list[float]]:
    # AAA strongest, then BBB, then CCC; DDD is falling (never selected).
    return {
        "AAA": rising(100.0, step=0.04),
        "BBB": rising(50.0, step=0.03),
        "CCC": rising(20.0, step=0.02),
        "DDD": falling(10.0),
    }


@pytest.fixture
def real_orders(monkeypatch):
    """Remove the dry-run flags the sandbox sets, so brokers and the engine really act."""
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)


@pytest.fixture
def ledger(tmp_path):
    book = Ledger(tmp_path / "ledger.db")
    yield book
    book.close()


@pytest.fixture
def approvals(tmp_path):
    store = ApprovalStore(tmp_path / "approvals.db")
    yield store
    store.close()


class SpyBroker:
    """A broker double that records what it is asked to send and fills nothing."""

    is_live = False

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def submit(self, symbol, side, notional_usd=None, quantity=None, ref_id=None):
        self.calls.append({"symbol": symbol, "side": side, "notional_usd": notional_usd, "quantity": quantity, "ref_id": ref_id})
        return {"ref_id": ref_id, "symbol": symbol, "side": side, "status": "filled"}


@pytest.fixture
def make_engine(tmp_path, ledger, approvals):
    def build(cfg: Config | None = None, broker=None, closes=None, prices=None, dry_run=False, deposit=300.0, **kwargs):
        cfg = cfg or Config(allowlist=SYMBOLS, core_symbol="AAA")
        table = dict(PRICES if prices is None else prices)
        quote = table.__getitem__
        if deposit:
            ledger.record_deposit(deposit, "test-deposit")
        home = tmp_path / "home"
        home.mkdir(exist_ok=True)
        engine = Engine(
            cfg, ledger, broker if broker is not None else PaperBroker(ledger, quote), approvals,
            (lambda: closes) if closes is not None else default_closes, quote, home, dry_run=dry_run, **kwargs,
        )
        engine.price_table = table
        return engine

    return build


# --------------------------------------------------------------------------- a broker that does not fill at once


class SlowRobinhood:
    """In-memory stand-in for the Robinhood tool server. Orders stay queued until the test fills them.

    Answers use the confirmed real shape {"data": {...}, "guide": "..."}. As on the real service, a
    placed order is stored under another ref_id than the one the client sent; the client's ref_id
    is only used to de-duplicate a repeated place call.
    """

    def __init__(self, prices, account="ACC1", buying_power=300.0):
        self.prices = dict(prices)
        self.account = account
        self.buying_power = buying_power
        self.agentic = True
        self.orders = []          # as the broker stores them
        self.by_client_ref = {}   # client ref_id -> order (server-side idempotency)
        self.holdings = {}        # symbol -> shares the broker really holds
        self.calls = []
        self.fail = set()         # tool names that raise
        self.place_error = None   # exception raised by the next place call
        self.lost_order_arrives = False
        self.review = {"order_checks": [], "customer_approval_required": False}
        self.history = {}         # symbol -> [(YYYY-MM, close)]
        self.now = "2026-11-02T15:00:00+00:00"

    def __call__(self, name, args):
        self.calls.append((name, dict(args)))
        if name in self.fail:
            raise RuntimeError(f"{name}: connection lost")
        return {"data": getattr(self, "_" + name)(dict(args)), "guide": "(guide text)"}

    # -- helpers for tests -------------------------------------------------------
    def names(self):
        return [name for name, _ in self.calls]

    def placed(self):
        return [args for name, args in self.calls if name == "place_equity_order"]

    def dollars_placed(self, side="buy"):
        return sum(float(a.get("dollar_amount") or 0) for a in self.placed() if a["side"] == side)

    def fill(self, order=None, fraction=1.0):
        for item in ([order] if order is not None else list(self.orders)):
            if item["state"] not in ("queued", "partially_filled"):
                continue
            price = self.prices[item["symbol"]]
            total = float(item["dollar_amount"]) / price if item.get("dollar_amount") else float(item["quantity"])
            shares = round(total * fraction, 6)
            already = float(item.get("cumulative_quantity") or 0)
            item.update(
                state="filled" if fraction >= 1.0 else "partially_filled",
                cumulative_quantity=str(shares), average_price=str(price), last_transaction_at=self.now,
            )
            sign = 1 if item["side"] == "buy" else -1
            self.holdings[item["symbol"]] = round(self.holdings.get(item["symbol"], 0.0) + sign * (shares - already), 6)
            self.buying_power -= sign * (shares - already) * price

    def cancel(self, order):
        order["state"] = "cancelled"

    # -- tools --------------------------------------------------------------------
    def _get_accounts(self, args):
        return {"accounts": [{"account_number": "OTHER", "agentic_allowed": False},
                             {"account_number": self.account, "agentic_allowed": self.agentic}]}

    def _get_portfolio(self, args):
        return {"buying_power": f"{self.buying_power:.2f}", "equity": "0.00"}

    def _get_equity_positions(self, args):
        return {"positions": [{"symbol": s, "quantity": f"{q:.6f}", "average_buy_price": "1.00"}
                              for s, q in sorted(self.holdings.items()) if q > 0], "next": None}

    def _get_equity_quotes(self, args):
        return {"results": [{"quote": {"symbol": s, "last_trade_price": f"{self.prices[s]:.6f}", "has_traded": True,
                                       "state": "active"}} for s in args["symbols"] if s in self.prices]}

    def _get_equity_historicals(self, args):
        return {"results": [
            {"symbol": s, "interval": "month", "bounds": "regular",
             "bars": [{"begins_at": f"{month}-01T00:00:00Z", "close_price": f"{close:.6f}", "session": "reg"}
                      for month, close in self.history.get(s, [])]}
            for s in args["symbols"]
        ]}

    def _get_trade_approval_setting(self, args):
        return {"trade_approval_required": False}

    def _review_equity_order(self, args):
        return self.review

    def _place_equity_order(self, args):
        error, self.place_error = self.place_error, None
        if error is not None and not self.lost_order_arrives:
            raise error
        order = self.by_client_ref.get(args["ref_id"])
        if order is None:
            order = {
                "id": f"order-{len(self.orders) + 1}", "ref_id": f"approval-{len(self.orders) + 1}",
                "symbol": args["symbol"], "side": args["side"], "state": "queued", "created_at": self.now,
                "dollar_amount": args.get("dollar_amount"), "quantity": args.get("quantity"),
                "cumulative_quantity": "0", "average_price": None, "placed_agent": "agentic", "agent_initiated": True,
            }
            self.orders.append(order)
            self.by_client_ref[args["ref_id"]] = order
        if error is not None:
            raise error
        return dict(order)

    def _get_equity_orders(self, args):
        found = [dict(o) for o in reversed(self.orders)]
        if args.get("order_id"):
            found = [o for o in found if o["id"] == args["order_id"]]
        if args.get("created_at_gte"):
            found = [o for o in found if o["created_at"][:10] >= args["created_at_gte"][:10]]
        return {"orders": found, "next": None}


LIVE_PRICES = {"GLD": 100.0, "IWM": 50.0, "QQQ": 200.0, "SPY": 400.0, "TLT": 80.0}
LIVE_SYMBOLS = ("GLD", "IWM", "QQQ", "SPY", "TLT")


def live_closes(winners):
    """Month-end closes in which `winners` rise (strongest first) and every other fund falls."""
    closes = {}
    for symbol in LIVE_SYMBOLS:
        if symbol in winners:
            closes[symbol] = rising(LIVE_PRICES[symbol], step=0.05 - 0.01 * winners.index(symbol))
        else:
            closes[symbol] = falling(LIVE_PRICES[symbol])
    return closes


@pytest.fixture
def live_world(tmp_path, ledger, approvals, real_orders):
    """An Engine in live mode over SlowRobinhood, set up the way the application sets it up."""
    from types import SimpleNamespace

    from meowth.broker import RobinhoodBroker

    def build(threshold=1e9, winners=("GLD", "QQQ", "SPY"), deposit=300.0, **cfg_overrides):
        fake = SlowRobinhood(LIVE_PRICES, buying_power=deposit)
        home = tmp_path / "home"
        home.mkdir(exist_ok=True)
        (home / "LIVE_OK").write_text("ok", encoding="utf-8")
        cfg = Config(mode="live", allowlist=LIVE_SYMBOLS, core_symbol="SPY", approval_threshold_usd=threshold, **cfg_overrides)
        if deposit:
            ledger.record_deposit(deposit, "live-deposit")
        world = SimpleNamespace(fake=fake, ledger=ledger, approvals=approvals, home=home, winners=list(winners))
        broker = RobinhoodBroker(fake, "ACC1", ledger)
        engine = Engine(
            cfg, ledger, broker, approvals, lambda: live_closes(tuple(world.winners)), fake.prices.__getitem__, home,
            paper_fallback=False,
        )
        engine.live_book = True
        world.engine, world.broker, world.cfg = engine, broker, cfg
        return world

    return build
