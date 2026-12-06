"""1.3.0: the daily chat budget shared by the whole fleet (fleet_budget.py) and Meowth's FleetMeter."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from meowth import fleet_budget
from meowth.fleet_budget import DAILY_CAP_USD, PEER_SHARE, FleetBudget
from meowth.llm import FleetMeter, UsageMeter


class Clock:
    def __init__(self, text="2026-11-19 10:00:00"):
        self.moment = datetime.fromisoformat(text)

    def __call__(self):
        return self.moment


def make(tmp_path, agent="Meowth", clock=None):
    return FleetBudget(agent, tmp_path, now=clock or Clock())


def test_the_cap_is_two_dollars_a_day_and_peers_get_three_quarters():
    assert DAILY_CAP_USD == 2.0 and PEER_SHARE == 0.75


def test_two_agents_share_one_total(tmp_path):
    meowth, zapp = make(tmp_path, "Meowth"), make(tmp_path, "Zapp")
    assert meowth.add(0.50) and zapp.add(0.75)
    view = make(tmp_path, "Key").snapshot()
    assert view["spent_usd"] == pytest.approx(1.25) and view["left_usd"] == pytest.approx(0.75)
    assert view["by_agent"] == {"Meowth": {"usd": 0.5, "calls": 1}, "Zapp": {"usd": 0.75, "calls": 1}}


def test_at_the_cap_nobody_may_call(tmp_path):
    meowth, key = make(tmp_path, "Meowth"), make(tmp_path, "Key")
    meowth.add(1.99)
    assert key.allow() is True
    key.add(0.02)
    assert meowth.allow() is False and key.allow() is False and key.allow("peer") is False


def test_bot_to_bot_talk_stops_at_its_share_and_the_owner_still_gets_answers(tmp_path):
    meowth, nines = make(tmp_path, "Meowth"), make(tmp_path, "NineS")
    meowth.add(1.00, kind="peer")
    assert nines.allow_peer() is True
    nines.add(0.50, kind="peer")  # 1.50 = three quarters of 2.00
    assert meowth.allow_peer() is False and nines.allow("peer") is False
    assert meowth.allow() is True  # the owner's own questions still get through


def test_a_new_day_starts_from_zero(tmp_path):
    clock = Clock()
    budget = make(tmp_path, clock=clock)
    budget.add(2.5)
    assert budget.allow() is False
    clock.moment = datetime.fromisoformat("2026-11-20 00:00:01")
    assert budget.allow() is True and budget.snapshot()["spent_usd"] == 0.0


def test_owner_settings_can_lower_the_cap_but_never_raise_it(tmp_path):
    budget = make(tmp_path)
    (tmp_path / "chat_budget_settings.json").write_text('{"daily_cap_usd": 0.5}', encoding="utf-8")
    assert budget.cap_usd() == 0.5
    budget.add(0.5)
    assert budget.allow() is False
    (tmp_path / "chat_budget_settings.json").write_text('{"daily_cap_usd": 500}', encoding="utf-8")
    assert budget.cap_usd() == DAILY_CAP_USD
    (tmp_path / "chat_budget_settings.json").write_text('{"daily_cap_usd": 0}', encoding="utf-8")
    assert budget.cap_usd() == 0.0 and make(tmp_path, "Zapp").allow() is False
    for junk in ("not json", '{"daily_cap_usd": "lots"}', '{"daily_cap_usd": -1}', "[]", '{"daily_cap_usd": true}'):
        (tmp_path / "chat_budget_settings.json").write_text(junk, encoding="utf-8")
        assert budget.cap_usd() == DAILY_CAP_USD, junk


@pytest.mark.parametrize("junk", ["", "{", "[]", '{"day": 5}', '{"day": "2026-11-19", "spent_usd": -1}',
                                  '{"day": "2026-11-19", "spent_usd": 0, "by_agent": {"Zapp": {"usd": "x", "calls": 1}}}'])
def test_a_damaged_file_means_no_chat_today_and_is_kept_aside(tmp_path, junk):
    (tmp_path / "chat_budget.json").write_text(junk, encoding="utf-8")
    clock = Clock()
    budget = make(tmp_path, clock=clock)
    view = budget.snapshot()
    assert view["damaged"] is True and budget.allow() is False
    budget.add(0.01)  # writing keeps the day closed and saves the damaged bytes
    assert (tmp_path / "chat_budget.json.bad").read_text(encoding="utf-8") == junk
    assert make(tmp_path, "Key", clock).allow() is False
    clock.moment = datetime.fromisoformat("2026-11-20 08:00:00")
    assert make(tmp_path, "Key", clock).allow() is True  # the damage ends with its day


def test_a_busy_lock_keeps_the_cost_in_memory_and_writes_it_later(tmp_path, monkeypatch):
    budget = make(tmp_path)
    monkeypatch.setattr(fleet_budget, "LOCK_TRIES", 2)
    monkeypatch.setattr(fleet_budget, "LOCK_WAIT_SECONDS", 0.0)
    with fleet_budget._file_lock(budget.lock_path):  # another agent is writing
        if sys.platform != "win32":
            pytest.skip("flock is per open file description; the busy case is exercised on Windows")
        assert budget.add(1.95) is False
        assert not budget.path.exists()
        assert budget.snapshot()["spent_usd"] == pytest.approx(1.95)  # still counts for this agent
    assert budget.add(0.10) is True
    assert json.loads(budget.path.read_text(encoding="utf-8"))["spent_usd"] == pytest.approx(2.05)
    assert budget.allow() is False


def test_bad_arguments_are_refused(tmp_path):
    budget = make(tmp_path)
    for cost in (-0.01, float("nan"), float("inf"), "1", True, None):
        with pytest.raises(ValueError):
            budget.add(cost)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        budget.add(0.1, kind="boss")
    with pytest.raises(ValueError):
        budget.allow("anyone")
    with pytest.raises(ValueError):
        FleetBudget("  ", tmp_path)


def test_many_processes_adding_at_once_lose_nothing(tmp_path):
    """Four separate Python processes each add 25 x one cent: the file must say exactly one dollar."""
    script = (
        "import sys; sys.path.insert(0, sys.argv[1])\n"
        "from meowth.fleet_budget import FleetBudget\n"
        "b = FleetBudget(sys.argv[3], sys.argv[2])\n"
        "ok = all([b.add(0.01) for _ in range(25)])\n"
        "ok = b.flush() and ok\n"
        "sys.exit(0 if ok else 3)\n"
    )
    root = str(Path(fleet_budget.__file__).resolve().parents[1])
    procs = [subprocess.Popen([sys.executable, "-c", script, root, str(tmp_path), name])
             for name in ("Meowth", "Zapp", "NineS", "Key")]
    assert [proc.wait(timeout=120) for proc in procs] == [0, 0, 0, 0]
    state = json.loads((tmp_path / "chat_budget.json").read_text(encoding="utf-8"))
    assert state["spent_usd"] == pytest.approx(1.00)
    assert {name: entry["calls"] for name, entry in state["by_agent"].items()} == {
        "Meowth": 25, "Zapp": 25, "NineS": 25, "Key": 25}


# --------------------------------------------------------------------------- Meowth's FleetMeter


def meter_pair(tmp_path, monthly_cap=5.0):
    inner = UsageMeter(tmp_path / "chat_usage.json", monthly_cap, 2.0, 10.0, 60)
    budget = FleetBudget("Meowth", tmp_path / "fleet", now=Clock())
    return FleetMeter(inner, budget), inner, budget


def test_fleet_meter_counts_every_cost_in_both_places(tmp_path):
    meter, inner, budget = meter_pair(tmp_path)
    cost = meter.record(100_000, 10_000)  # 0.20 + 0.10
    assert cost == pytest.approx(0.30) and inner.spent_this_month() == pytest.approx(0.30)
    meter.add_cost(50_000, 0)
    view = budget.snapshot()
    assert view["spent_usd"] == pytest.approx(0.40)
    assert view["by_agent"]["Meowth"] == {"usd": pytest.approx(0.40), "calls": 1}  # add_cost is not a call
    assert meter.monthly_cap_usd == 5.0 and meter.calls_today() == 1  # the rest passes straight through


def test_fleet_meter_needs_both_caps_to_agree(tmp_path):
    meter, inner, budget = meter_pair(tmp_path)
    assert meter.allow() is True
    FleetBudget("Zapp", tmp_path / "fleet", now=Clock()).add(2.0)  # the fleet's day is spent by someone else
    assert inner.allow() is True and meter.allow() is False and meter.allow_peer() is False


def test_fleet_meter_tags_bot_to_bot_calls_as_peer_spending(tmp_path):
    meter, _inner, budget = meter_pair(tmp_path)
    with meter.peer_spend():
        meter.record(700_000, 10_000)  # 1.40 + 0.10 = the whole peer share
        assert meter.allow() is False  # inside the block allow() asks about peer talk
    view = budget.snapshot()
    assert view["peer_usd"] == pytest.approx(1.50)
    assert meter.allow() is True and meter.allow_peer() is False


def test_fleet_meter_fails_closed_when_the_budget_breaks(tmp_path):
    class Broken:
        def allow(self, kind="owner"):
            raise OSError("disk gone")

        def add(self, *args, **kwargs):
            raise OSError("disk gone")

    inner = UsageMeter(tmp_path / "chat_usage.json", 5.0, 2.0, 10.0, 60)
    meter = FleetMeter(inner, Broken())
    assert meter.allow() is False and meter.allow_peer() is False
    assert meter.record(1000, 1000) == pytest.approx(0.012)  # the reply being written is still counted locally
