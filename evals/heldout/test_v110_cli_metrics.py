"""Meowth 1.1.0 held-out tests: metrics file edges, run/rebalance metrics, stale open, config, doctor and the key in `run` (R32, R41, R42, R43)."""
import json
import logging
import math
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402

from meowth.app import HomePaths, append_fleet_metric  # noqa: E402
from meowth.config import Config, load_config  # noqa: E402
from meowth.llm import UsageMeter  # noqa: E402

SECRET_ENV = (
    "ANTHROPIC_API_KEY", "AGENTS_CHANNEL_ID", "AGENT_PEERS", "CLAUDIA_BOT_USER_ID",
    "DISCORD_BOT_TOKEN", "MEOWTH_DISCORD_CHANNEL_ID", "MEOWTH_OWNER_USER_ID",
)
KEY = "sk-ant-test-0000"
FAKE_DISCORD = "fake-discord-token-for-tests-0000"
DISCORD_SETTINGS = {
    "DISCORD_BOT_TOKEN": FAKE_DISCORD, "MEOWTH_DISCORD_CHANNEL_ID": "5050", "MEOWTH_OWNER_USER_ID": "2002",
    "AGENTS_CHANNEL_ID": "6060", "AGENT_PEERS": "Zapp=11,NineS=22,Key=33,Meowth=44", "CLAUDIA_BOT_USER_ID": "88",
}
RUN_WINDOW_S = 30.0  # R41: equity_usd within 30 s of starting; one shared deadline per `run` process
OPEN_TIMEOUT_S = 15
_CLI_STATE = {"timed_out": None}


@pytest.fixture(autouse=True)
def _runner_env(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    monkeypatch.setenv("TRIUMVIRATE_SANDBOX", "1")
    for name in SECRET_ENV:
        monkeypatch.delenv(name, raising=False)


def cli_env(**extra):
    env = dict(os.environ)
    for name in SECRET_ENV + ("MEOWTH_DASHBOARD_PORT",):
        env.pop(name, None)
    env.update(PYTHONPATH=str(PROJECT_ROOT), DRY_RUN="1", TRIUMVIRATE_SANDBOX="1", PYTHONIOENCODING="utf-8")
    env.update(extra)
    return env


def run_cli(args, cwd, env=None, timeout=60):
    """Runs `python -m meowth <args>`; after the first timeout in this module every later CLI call fails at once."""
    if _CLI_STATE["timed_out"]:
        pytest.fail(f"failing fast: an earlier CLI call timed out ({_CLI_STATE['timed_out']})")
    try:
        return subprocess.run([sys.executable, "-m", "meowth", *args], capture_output=True, text=True,
                              timeout=timeout, env=env if env is not None else cli_env(), cwd=str(cwd),
                              encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        _CLI_STATE["timed_out"] = f"`meowth {args[0]}` after {timeout} s"
        pytest.fail(f"`python -m meowth {args[0]}` did not finish within {timeout} s")


def parse_ts(ts):
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def metric_lines(home):
    path = home / "logs" / "fleet_metrics.jsonl"
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    return rows


def utc_day(row):
    return parse_ts(row["ts"]).astimezone(timezone.utc).date()


def equity_lines(home):
    return [r for r in metric_lines(home) if isinstance(r, dict) and r.get("metric") == "equity_usd"]


def equity_day_counts(home):
    counts = {}
    for row in equity_lines(home):
        counts[utc_day(row)] = counts.get(utc_day(row), 0) + 1
    return counts


def assert_one_equity_line_per_day(home, start_days):
    """Every UTC day has at most one equity_usd line and the start day (or today) has exactly one."""
    counts = equity_day_counts(home)
    assert all(n <= 1 for n in counts.values()), counts
    assert any(counts.get(day, 0) == 1 for day in start_days), (counts, start_days)


def seed_metric(home, row):
    logs = home / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    with open(logs / "fleet_metrics.jsonl", "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(row) + "\n")


class RunProc:
    """One `python -m meowth run` process: every check that waits on it shares one deadline, and after the first
    timeout (or an early exit) every later check fails at once, so a hung build cannot hold the suite for minutes."""

    def __init__(self, home, base, env, seed=None, window=RUN_WINDOW_S):
        self.home = home
        self.seed = seed
        self.window = window
        self.failed = None
        self.log_path = base / f"{home.name}_run.log"
        self._log = open(self.log_path, "w", encoding="utf-8")
        self.started = datetime.now(timezone.utc)
        self.deadline = time.monotonic() + window
        self.proc = subprocess.Popen([sys.executable, "-m", "meowth", "run", "--home", str(home)], env=env,
                                     cwd=str(base), stdout=self._log, stderr=subprocess.STDOUT)

    def tail(self):
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
        except OSError:
            return ""

    def start_days(self):
        return {self.started.date(), datetime.now(timezone.utc).date()}

    def _fail(self, why):
        if self.failed is None:
            self.failed = why
        pytest.fail(f"{why}; exit={self.proc.poll()}; log={self.tail()}")

    def _check_not_failed(self):
        if self.failed is not None:
            pytest.fail(f"failing fast: this `run` process already failed ({self.failed})")

    def wait_for(self, predicate, what):
        self._check_not_failed()
        while True:
            value = predicate()
            if value:
                return value
            if self.proc.poll() is not None:
                value = predicate()
                if value:
                    return value
                self._fail(f"{what}: `run` exited first")
            if time.monotonic() >= self.deadline:
                self._fail(f"{what}: not seen within {self.window:.0f} s of starting `run`")
            time.sleep(0.1)

    def watch_until_deadline(self, check):
        """Calls check() every 0.1 s until the shared deadline; the process must stay up the whole time."""
        self._check_not_failed()
        while True:
            check()
            if self.proc.poll() is not None:
                self._fail("`run` exited during its 30 s window")
            if time.monotonic() >= self.deadline:
                check()
                return
            time.sleep(0.1)

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        if not self._log.closed:
            self._log.close()


def started_marker(home):
    return (home / "data" / "dashboard.json").exists() or any(home.rglob("health.json"))


# ---------------------------------------------------------------- run (both processes start together, first test)

@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    """Starts both `run` processes at once so their 30 s windows overlap with each other and with this module's other tests."""
    base = tmp_path_factory.mktemp("v110_runs")
    seeded = base / "seeded"
    seeded.mkdir()
    previous = base / "previous"
    previous.mkdir()
    now = datetime.now(timezone.utc)
    today_row = {"ts": now.isoformat(), "metric": "equity_usd", "value": 0.0}
    yesterday_row = {"ts": (now - timedelta(days=1)).isoformat(), "metric": "equity_usd", "value": 0.0}
    seed_metric(seeded, today_row)
    seed_metric(previous, yesterday_row)
    procs = {}
    try:
        # The seeded home's process also carries a fake ANTHROPIC_API_KEY (R32 check at the end of this module).
        procs["seeded"] = RunProc(seeded, base, cli_env(ANTHROPIC_API_KEY=KEY), seed=today_row)
        procs["previous"] = RunProc(previous, base, cli_env(), seed=yesterday_row)
        yield procs
    finally:
        for run in procs.values():
            run.stop()


def test_r41_run_adds_today_equity_line_after_yesterdays(runs):
    """R41: a line from the previous UTC day does not stop the start day's equity_usd line, and old lines are kept."""
    run = runs["previous"]
    seed_day = utc_day(run.seed)
    run.wait_for(lambda: [r for r in equity_lines(run.home) if utc_day(r) != seed_day], "start day's equity_usd line")
    rows = metric_lines(run.home)
    assert rows[0] == run.seed
    new = [r for r in equity_lines(run.home) if utc_day(r) != seed_day]
    assert utc_day(new[0]) in run.start_days()
    assert_one_equity_line_per_day(run.home, run.start_days())
    assert run.proc.poll() is None
    run.stop()


# ---------------------------------------------------------------- append_fleet_metric

def test_r41_append_fleet_metric_converts_now_to_utc(tmp_path):
    """R41: the ts written is the same instant in UTC when now has another offset."""
    home = tmp_path / "home"
    home.mkdir()
    when = datetime(2026, 11, 11, 19, 15, tzinfo=timezone(timedelta(hours=-8)))
    append_fleet_metric(HomePaths(home), "equity_usd", 0.0, now=when)
    rows = metric_lines(home)
    assert len(rows) == 1
    assert set(rows[0]) == {"ts", "metric", "value"}
    assert parse_ts(rows[0]["ts"]) == when
    assert utc_day(rows[0]).isoformat() == "2026-11-12"


def test_r41_append_fleet_metric_never_raises_on_file_error(tmp_path, caplog):
    """R41: when logs/ cannot be created append_fleet_metric logs a warning and does not raise."""
    caplog.set_level(logging.WARNING)
    home = tmp_path / "home"
    home.mkdir()
    (home / "logs").write_text("I am a file, not a folder", encoding="utf-8")
    append_fleet_metric(HomePaths(home), "equity_usd", 1.0)
    assert (home / "logs").read_text(encoding="utf-8") == "I am a file, not a folder"
    assert any(r.levelno >= logging.WARNING for r in caplog.records)


@pytest.mark.parametrize("value", [float("-inf"), False, float("nan")])
def test_r41_append_fleet_metric_skips_bad_values_but_keeps_good_ones(tmp_path, value):
    """R41: bad values write nothing while good values around them are still appended."""
    home = tmp_path / "home"
    home.mkdir()
    paths = HomePaths(home)
    append_fleet_metric(paths, "equity_usd", 10.0)
    append_fleet_metric(paths, "equity_usd", value)
    append_fleet_metric(paths, "chat_reply_seconds", 1.25)
    rows = metric_lines(home)
    assert [(r["metric"], r["value"]) for r in rows] == [("equity_usd", 10.0), ("chat_reply_seconds", 1.25)]
    raw = (home / "logs" / "fleet_metrics.jsonl").read_bytes()
    assert raw.endswith(b"\n") and b"\r\n" not in raw


def test_r41_each_rebalance_appends_its_own_runtime_line(tmp_path):
    """R41: two `rebalance --dry-run` runs append two rebalance_runtime_s lines and keep earlier lines."""
    home = tmp_path / "home"
    home.mkdir()
    seed_metric(home, {"ts": "2026-01-01T00:00:00+00:00", "metric": "chat_reply_seconds", "value": 1.0})
    for _ in range(2):
        r = run_cli(["rebalance", "--home", str(home), "--dry-run"], tmp_path)
        assert r.returncode == 0, r.stdout + r.stderr
    rows = metric_lines(home)
    assert rows[0] == {"ts": "2026-01-01T00:00:00+00:00", "metric": "chat_reply_seconds", "value": 1.0}
    runtimes = [r for r in rows if r.get("metric") == "rebalance_runtime_s"]
    assert len(runtimes) == 2
    for row in runtimes:
        assert isinstance(row["value"], (int, float)) and not isinstance(row["value"], bool)
        assert math.isfinite(row["value"]) and row["value"] >= 0


# ---------------------------------------------------------------- open (not running)

def test_r42_open_with_stale_lock_and_token_only(tmp_path):
    """R42: a left-over lock file nobody holds still means not running; a lone token file is removed."""
    home = tmp_path / "home"
    data = home / "data"
    data.mkdir(parents=True)
    (data / "meowth.lock").write_text("", encoding="utf-8")
    (data / "dashboard.token").write_text("stale-token-value", encoding="utf-8")
    r = run_cli(["open", "--home", str(home), "--no-browser", "--show-link"], tmp_path)
    out = r.stdout + r.stderr
    assert r.returncode == 1
    assert "not running" in out.lower()
    assert not (data / "dashboard.token").exists()
    assert not (data / "dashboard.json").exists()


# ---------------------------------------------------------------- config

@pytest.mark.parametrize("kw", [{"chat_model": 5}, {"chat_model": None}, {"chat_max_calls_per_day": False},
                                {"chat_max_calls_per_day": 3.0}, {"chat_price_out_per_mtok": -10.0}])
def test_r43_config_rejects_wrong_types(kw):
    """R43: a non-string chat_model, a bool or float call limit and a negative price are rejected."""
    with pytest.raises(ValueError):
        Config(**kw).validate()


@pytest.mark.parametrize("body", [
    "chat_max_calls_per_day = true\n", "chat_monthly_cap_usd = nan\n", "chat_price_out_per_mtok = inf\n",
    "chat_price_in_per_mtok = -1.0\n", "chat_models = \"x\"\n",
])
def test_r43_load_config_rejects_bad_chat_values(tmp_path, body):
    """R43: load_config rejects bool, NaN, infinite or negative chat values and misspelled keys."""
    path = tmp_path / "config.toml"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(ValueError):
        load_config(path)


def test_r43_load_config_zero_chat_limits_load(tmp_path):
    """R43: a chat cap of 0 and a call limit of 0 load and validate."""
    path = tmp_path / "config.toml"
    path.write_text("chat_monthly_cap_usd = 0.0\nchat_max_calls_per_day = 0\n", encoding="utf-8")
    cfg = load_config(path)
    assert cfg.chat_monthly_cap_usd == 0.0 and cfg.chat_max_calls_per_day == 0


# ---------------------------------------------------------------- doctor

def chat_lines(out):
    return [line.strip() for line in out.splitlines() if line.strip().startswith("chat: ")]


def test_r43_doctor_shows_spend_from_usage_file_and_peers_without_meowth(tmp_path):
    """R43: with all six Discord settings set (AGENT_PEERS without Meowth) doctor says exactly 'chat: on', reads the spend from data/chat_usage.json and reports Meowth missing from AGENT_PEERS."""
    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    meter = UsageMeter(home / "data" / "chat_usage.json", monthly_cap_usd=5.0, price_in_per_mtok=2.0,
                       price_out_per_mtok=10.0)
    meter.record(1_000_000, 100_000)
    env = cli_env(ANTHROPIC_API_KEY=KEY, **dict(DISCORD_SETTINGS, AGENT_PEERS="Zapp=11,Key=33"))
    r = run_cli(["doctor", "--home", str(home)], tmp_path, env=env)
    out = r.stdout + r.stderr
    assert "chat spend this month: $3.00 of $5.00" in out
    assert chat_lines(out) == ["chat: on"], out
    assert "AGENT_PEERS includes Meowth: no" in out
    assert "AGENTS_CHANNEL_ID: set" in out and "CLAUDIA_BOT_USER_ID: set" in out
    assert KEY not in out and FAKE_DISCORD not in out


def test_r43_doctor_chat_line_not_changed_by_other_dry_run_values(tmp_path):
    """R43: with DRY_RUN=1, TRIUMVIRATE_SANDBOX='yes', a fake key and every Discord setting unset, doctor's chat line is exactly 'chat: on'."""
    home = tmp_path / "home"
    home.mkdir()
    env = cli_env(ANTHROPIC_API_KEY=KEY, DRY_RUN="1", TRIUMVIRATE_SANDBOX="yes")
    r = run_cli(["doctor", "--home", str(home)], tmp_path, env=env)
    out = r.stdout + r.stderr
    assert chat_lines(out) == ["chat: on"], out
    assert "chat spend this month: $0.00 of $5.00" in out
    assert "AGENTS_CHANNEL_ID: not set" in out and "CLAUDIA_BOT_USER_ID: not set" in out
    assert "AGENT_PEERS includes Meowth: no" in out
    assert KEY not in out


@pytest.mark.parametrize("case", ["cap_zero", "calls_zero", "meter_at_cap"])
def test_r43_doctor_chat_off_for_zero_limits_or_reached_cap(tmp_path, case):
    """R43: with a key set, doctor says 'chat: off (<reason>)' for chat_monthly_cap_usd = 0 or chat_max_calls_per_day = 0 in config.toml, and for a spending file at the cap."""
    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    extra = dict(DISCORD_SETTINGS)
    if case == "cap_zero":
        (home / "config.toml").write_text("chat_monthly_cap_usd = 0.0\n", encoding="utf-8")
    elif case == "calls_zero":
        (home / "config.toml").write_text("chat_max_calls_per_day = 0\n", encoding="utf-8")
        extra = {}
    else:
        meter = UsageMeter(home / "data" / "chat_usage.json", monthly_cap_usd=5.0, price_in_per_mtok=2.0,
                           price_out_per_mtok=10.0)
        meter.record(2_500_000, 0)
        assert meter.allow() is False
    r = run_cli(["doctor", "--home", str(home)], tmp_path, env=cli_env(ANTHROPIC_API_KEY=KEY, **extra))
    out = r.stdout + r.stderr
    lines = chat_lines(out)
    assert len(lines) == 1 and re.fullmatch(r"chat: off \(.+\)", lines[0]), out
    assert "dry" not in lines[0].lower() and "sandbox" not in lines[0].lower(), out
    assert "ANTHROPIC_API_KEY: set" in out
    if case == "meter_at_cap":
        assert "chat spend this month: $5.00 of $5.00" in out
    assert KEY not in out and FAKE_DISCORD not in out


def test_r43_doctor_damaged_usage_file_turns_chat_off(tmp_path):
    """R43: a damaged spending file makes doctor say chat off with a reason, without printing the key."""
    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    (home / "data" / "chat_usage.json").write_text("{{{ broken", encoding="utf-8")
    env = cli_env(ANTHROPIC_API_KEY=KEY, AGENT_PEERS="zapp=11,meowth=44", CLAUDIA_BOT_USER_ID="")
    r = run_cli(["doctor", "--home", str(home)], tmp_path, env=env)
    out = r.stdout + r.stderr
    assert "chat: off (" in out, out
    assert "AGENT_PEERS includes Meowth: yes" in out
    assert "CLAUDIA_BOT_USER_ID: not set" in out
    assert KEY not in out


def test_r43_doctor_empty_key_counts_as_unset(tmp_path):
    """R43: an empty ANTHROPIC_API_KEY counts as not set and chat is off."""
    home = tmp_path / "home"
    home.mkdir()
    env = cli_env(ANTHROPIC_API_KEY="", AGENTS_CHANNEL_ID="")
    r = run_cli(["doctor", "--home", str(home)], tmp_path, env=env)
    out = r.stdout + r.stderr
    assert "ANTHROPIC_API_KEY: not set" in out
    assert "AGENTS_CHANNEL_ID: not set" in out
    assert "chat: off (" in out


# ---------------------------------------------------------------- run, seeded home (kept last: shares one deadline)

def test_r41_run_skips_equity_line_when_today_already_has_one(runs):
    """R41: when the start day already has an equity_usd line, `run` appends no second one for the whole 30 s window."""
    run = runs["seeded"]
    seed_day = utc_day(run.seed)

    def check():
        counts = equity_day_counts(run.home)
        assert counts.get(seed_day, 0) == 1, counts
        assert all(n <= 1 for n in counts.values()), counts

    run.watch_until_deadline(check)
    assert started_marker(run.home), f"`run` showed no sign of starting (no dashboard.json or health.json); log={run.tail()}"
    assert metric_lines(run.home)[0] == run.seed
    assert run.proc.poll() is None


def test_r42_open_while_running_then_not_running_after_stop(runs):
    """R42: `open` prints the Dashboard link and exits 0 while Meowth runs; after terminate() it exits 1 (retried for about 3 s) and cleans up."""
    run = runs["seeded"]
    data = run.home / "data"
    run.wait_for(lambda: (data / "dashboard.json").exists(), "data/dashboard.json")
    r = run_cli(["open", "--home", str(run.home), "--no-browser"], run.home.parent, timeout=OPEN_TIMEOUT_S)
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert "not running" not in out.lower()
    assert any(re.fullmatch(r"Dashboard: http://127\.0\.0\.1:\d{1,5}/", line.strip()) for line in out.splitlines()), out
    assert (data / "dashboard.json").exists()
    assert run.proc.poll() is None
    run.stop()
    assert run.proc.poll() is not None
    give_up = time.monotonic() + 3.0
    while True:
        r2 = run_cli(["open", "--home", str(run.home), "--no-browser"], run.home.parent, timeout=OPEN_TIMEOUT_S)
        if r2.returncode == 1 or time.monotonic() >= give_up:
            break
        time.sleep(0.2)
    out2 = r2.stdout + r2.stderr
    assert r2.returncode == 1, out2
    assert "not running" in out2.lower()
    assert not (data / "dashboard.json").exists()
    assert not (data / "dashboard.token").exists()


def test_r32_run_with_api_key_never_writes_it_to_home_or_output(runs):
    """R32: `python -m meowth run` started with a fake ANTHROPIC_API_KEY writes the key to no file under home and not to its captured output."""
    run = runs["seeded"]
    if run.proc.poll() is None:
        run.wait_for(lambda: started_marker(run.home), "dashboard.json or health.json")
    run.stop()
    files = [p for p in run.home.rglob("*") if p.is_file()]
    assert files
    for path in files:
        blob = path.read_bytes()
        assert KEY.encode("utf-8") not in blob and KEY.encode("utf-16-le") not in blob, path
    output = run.log_path.read_bytes()
    assert KEY.encode("utf-8") not in output and KEY.encode("utf-16-le") not in output
