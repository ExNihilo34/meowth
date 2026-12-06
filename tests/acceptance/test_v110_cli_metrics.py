"""Meowth 1.1.0 visible acceptance tests: fleet metrics, CLI, config and doctor (R41, R42, R43)."""
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402

from meowth import roundtable  # noqa: E402
from meowth.app import HomePaths, append_fleet_metric  # noqa: E402
from meowth.config import Config, load_config  # noqa: E402

SECRET_ENV = (
    "ANTHROPIC_API_KEY", "AGENTS_CHANNEL_ID", "AGENT_PEERS", "CLAUDIA_BOT_USER_ID",
    "DISCORD_BOT_TOKEN", "MEOWTH_DISCORD_CHANNEL_ID", "MEOWTH_OWNER_USER_ID",
)
KEY = "sk-ant-test-0000"
FAKE_DISCORD = "fake-discord-token-for-tests-0000"
DISCORD_SETTINGS = {
    "DISCORD_BOT_TOKEN": FAKE_DISCORD, "MEOWTH_DISCORD_CHANNEL_ID": "500", "MEOWTH_OWNER_USER_ID": "1001",
    "AGENTS_CHANNEL_ID": "600", "AGENT_PEERS": "Zapp=1,NineS=2,Key=3,Meowth=4", "CLAUDIA_BOT_USER_ID": "77",
}
RUN_WINDOW_S = 30.0  # R41: equity_usd within 30 s of starting; one shared deadline per `run` process
OPEN_TIMEOUT_S = 15
_CLI_STATE = {"timed_out": None}
PINNED_SHA256 = "aa0bd1901ef8eebefba16c0db9cd632d64ad7516f218c72249c48f81880aa5a3"
NAN = float("nan")
INF = float("inf")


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


def equity_lines(home):
    return [r for r in metric_lines(home) if isinstance(r, dict) and r.get("metric") == "equity_usd"]


def utc_day(row):
    return parse_ts(row["ts"]).astimezone(timezone.utc).date()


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


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


class RunProc:
    """One `python -m meowth run` process: every check that waits on it shares one deadline, and after the first
    timeout (or an early exit) every later check fails at once, so a hung build cannot hold the suite for minutes."""

    def __init__(self, home, base, env, window=RUN_WINDOW_S):
        self.home = home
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

    def _fail(self, why):
        if self.failed is None:
            self.failed = why
        pytest.fail(f"{why}; exit={self.proc.poll()}; log={self.tail()}")

    def wait_for(self, predicate, what):
        if self.failed is not None:
            pytest.fail(f"failing fast: this `run` process already failed ({self.failed})")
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


# ---------------------------------------------------------------- append_fleet_metric

def test_r41_append_fleet_metric_writes_one_json_line_each(tmp_path):
    """R41: append_fleet_metric appends one line with exactly ts (UTC), metric and value, creating logs/."""
    home = tmp_path / "home"
    home.mkdir()
    when = datetime(2026, 11, 11, 15, 30, tzinfo=timezone.utc)
    append_fleet_metric(HomePaths(home), "equity_usd", 123.45, now=when)
    append_fleet_metric(HomePaths(home), "chat_reply_seconds", 2, now=when)
    raw = (home / "logs" / "fleet_metrics.jsonl").read_bytes()
    assert b"\r\n" not in raw
    lines = raw.decode("utf-8").splitlines()
    assert len(lines) == 2
    first, second = json.loads(lines[0]), json.loads(lines[1])
    assert set(first) == {"ts", "metric", "value"}
    assert first["metric"] == "equity_usd" and first["value"] == pytest.approx(123.45)
    assert parse_ts(first["ts"]) == when
    assert second["metric"] == "chat_reply_seconds" and second["value"] == 2


@pytest.mark.parametrize("metric,value", [("equity_usd", NAN), ("equity_usd", INF), ("equity_usd", True), ("", 1.0)])
def test_r41_append_fleet_metric_writes_nothing_for_invalid_input(tmp_path, metric, value):
    """R41: a non-finite or bool value, or an empty metric name, writes nothing."""
    home = tmp_path / "home"
    home.mkdir()
    append_fleet_metric(HomePaths(home), metric, value)
    path = home / "logs" / "fleet_metrics.jsonl"
    assert not path.exists() or path.read_text(encoding="utf-8").strip() == ""


def test_r41_rebalance_dry_run_appends_one_runtime_line(tmp_path):
    """R41: `python -m meowth rebalance --dry-run` appends one rebalance_runtime_s line."""
    home = tmp_path / "home"
    home.mkdir()
    r = run_cli(["rebalance", "--home", str(home), "--dry-run"], tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    rows = [row for row in metric_lines(home) if row.get("metric") == "rebalance_runtime_s"]
    assert len(rows) == 1
    assert set(rows[0]) == {"ts", "metric", "value"}
    assert is_number(rows[0]["value"]) and rows[0]["value"] >= 0
    parse_ts(rows[0]["ts"])


# ---------------------------------------------------------------- open (not running)

def test_r42_open_without_running_meowth_exits_1_and_cleans_up(tmp_path):
    """R42: `open` with no Meowth holding the lock says not running, removes left-over files and exits 1."""
    home = tmp_path / "home"
    data = home / "data"
    data.mkdir(parents=True)
    (data / "dashboard.json").write_text('{"port": 8765, "pid": 999999}', encoding="utf-8")
    (data / "dashboard.token").write_text("deadbeefdeadbeef", encoding="utf-8")
    r = run_cli(["open", "--home", str(home), "--no-browser"], tmp_path)
    assert r.returncode == 1
    assert "not running" in (r.stdout + r.stderr).lower()
    assert not (data / "dashboard.json").exists()
    assert not (data / "dashboard.token").exists()


# ---------------------------------------------------------------- config

def test_r43_config_chat_defaults():
    """R43: the five chat settings have the documented defaults and validate."""
    cfg = Config()
    assert cfg.chat_model == "claude-sonnet-5-5"
    assert cfg.chat_monthly_cap_usd == 5.0
    assert cfg.chat_max_calls_per_day == 60
    assert cfg.chat_price_in_per_mtok == 2.0
    assert cfg.chat_price_out_per_mtok == 10.0
    cfg.validate()


@pytest.mark.parametrize("kw", [
    {"chat_model": ""},
    {"chat_monthly_cap_usd": -0.01}, {"chat_monthly_cap_usd": NAN}, {"chat_monthly_cap_usd": INF},
    {"chat_price_in_per_mtok": 0.0}, {"chat_price_in_per_mtok": -1.0}, {"chat_price_in_per_mtok": NAN},
    {"chat_price_out_per_mtok": 0.0}, {"chat_price_out_per_mtok": INF},
    {"chat_max_calls_per_day": -1}, {"chat_max_calls_per_day": True}, {"chat_max_calls_per_day": 2.5},
])
def test_r43_config_rejects_invalid_chat_settings(kw):
    """R43: Config.validate rejects an empty model, a bad cap, a price <= 0 or non-finite, and a bad call limit."""
    with pytest.raises(ValueError):
        Config(**kw).validate()


def test_r43_config_zero_chat_limits_are_valid():
    """R43: a chat cap of 0 and a call limit of 0 are valid (they switch chat off)."""
    Config(chat_monthly_cap_usd=0.0).validate()
    Config(chat_max_calls_per_day=0).validate()


def test_r43_load_config_reads_chat_keys_and_defaults(tmp_path):
    """R43: load_config reads the five chat keys and a missing key takes its default."""
    full = tmp_path / "config.toml"
    full.write_text(
        'chat_model = "claude-test-model"\n'
        "chat_monthly_cap_usd = 2.5\n"
        "chat_max_calls_per_day = 12\n"
        "chat_price_in_per_mtok = 3.0\n"
        "chat_price_out_per_mtok = 15.0\n", encoding="utf-8")
    cfg = load_config(full)
    assert (cfg.chat_model, cfg.chat_monthly_cap_usd, cfg.chat_max_calls_per_day,
            cfg.chat_price_in_per_mtok, cfg.chat_price_out_per_mtok) == ("claude-test-model", 2.5, 12, 3.0, 15.0)
    minimal = tmp_path / "minimal.toml"
    minimal.write_text('mode = "practice"\n', encoding="utf-8")
    d = load_config(minimal)
    assert (d.chat_model, d.chat_monthly_cap_usd, d.chat_max_calls_per_day,
            d.chat_price_in_per_mtok, d.chat_price_out_per_mtok) == ("claude-sonnet-5-5", 5.0, 60, 2.0, 10.0)


@pytest.mark.parametrize("body", [
    "chat_cap_usd = 5.0\n", "chat_price_in_per_mtok = 0.0\n", 'chat_model = ""\n', "chat_max_calls_per_day = -3\n",
])
def test_r43_load_config_rejects_unknown_or_invalid_chat_keys(tmp_path, body):
    """R43: load_config raises ValueError for an unknown key or an invalid chat value."""
    path = tmp_path / "config.toml"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(ValueError):
        load_config(path)


# ---------------------------------------------------------------- doctor

@pytest.mark.parametrize("discord", ["all_set", "none_set"])
def test_r43_doctor_prints_chat_lines_without_secrets(tmp_path, discord):
    """R43: with DRY_RUN=1, TRIUMVIRATE_SANDBOX=1 and a fake key, doctor prints exactly 'chat: on' whether the six Discord settings are all set or all unset, and the other documented lines without key values."""
    home = tmp_path / "home"
    home.mkdir()
    extra = dict(DISCORD_SETTINGS) if discord == "all_set" else {}
    env = cli_env(ANTHROPIC_API_KEY=KEY, DRY_RUN="1", TRIUMVIRATE_SANDBOX="1", **extra)
    r = run_cli(["doctor", "--home", str(home)], tmp_path, env=env)
    out = r.stdout + r.stderr
    lines = [line.strip() for line in out.splitlines()]
    assert lines.count("chat: on") == 1, out
    assert not any(line.startswith("chat: ") and line != "chat: on" for line in lines), out
    assert "chat: off" not in out
    assert "chat model: claude-sonnet-5-5" in out
    assert "ANTHROPIC_API_KEY: set" in out
    if discord == "all_set":
        assert "AGENTS_CHANNEL_ID: set" in out
        assert "AGENT_PEERS includes Meowth: yes" in out
        assert "CLAUDIA_BOT_USER_ID: set" in out
    else:
        assert "AGENTS_CHANNEL_ID: not set" in out
        assert "AGENT_PEERS includes Meowth: no" in out
        assert "CLAUDIA_BOT_USER_ID: not set" in out
    assert "chat spend this month: $0.00 of $5.00" in out
    m = re.search(r"roundtable\.py sha256: ([0-9a-f]{64}) \(revision 2: (yes|no)\)", out)
    assert m, out
    actual = hashlib.sha256(Path(roundtable.__file__).read_bytes()).hexdigest()
    assert m.group(1) == actual
    assert m.group(2) == ("yes" if actual == PINNED_SHA256 else "no")
    assert "message content intent" in out.lower()
    assert KEY not in out and FAKE_DISCORD not in out


def test_r43_doctor_reports_chat_off_and_unset_settings(tmp_path):
    """R43: without settings doctor says chat off with a reason and shows each setting as not set."""
    home = tmp_path / "home"
    home.mkdir()
    r = run_cli(["doctor", "--home", str(home)], tmp_path)
    out = r.stdout + r.stderr
    m = re.search(r"chat: off \((.+)\)", out)
    assert m, out
    assert "dry" not in m.group(1).lower() and "sandbox" not in m.group(1).lower(), out
    assert "ANTHROPIC_API_KEY: not set" in out
    assert "AGENTS_CHANNEL_ID: not set" in out
    assert "AGENT_PEERS includes Meowth: no" in out
    assert "CLAUDIA_BOT_USER_ID: not set" in out
    assert "chat model: claude-sonnet-5-5" in out


# ---------------------------------------------------------------- run (one module-scoped process, kept last)

@pytest.fixture(scope="module")
def running(tmp_path_factory):
    base = tmp_path_factory.mktemp("v110_run")
    home = base / "home"
    home.mkdir()
    run = RunProc(home, base, cli_env())
    try:
        yield run
    finally:
        run.stop()


def test_r41_run_appends_equity_line_soon_after_start(running):
    """R41: `python -m meowth run` appends an equity_usd line to logs/fleet_metrics.jsonl within 30 s of starting."""
    rows = running.wait_for(lambda: equity_lines(running.home), "equity_usd line")
    row = rows[0]
    assert set(row) == {"ts", "metric", "value"}
    assert is_number(row["value"])
    assert utc_day(row) in {running.started.date(), datetime.now(timezone.utc).date()}


def test_r42_open_while_running_keeps_dashboard_files(running):
    """R42: while Meowth runs, `open --no-browser` prints 'Dashboard: http://127.0.0.1:<port>/', exits 0 and keeps the dashboard files."""
    home, proc = running.home, running.proc
    info = home / "data" / "dashboard.json"
    running.wait_for(lambda: info.exists(), "data/dashboard.json")
    present = [p for p in (info, home / "data" / "dashboard.token") if p.exists()]
    r = run_cli(["open", "--home", str(home), "--no-browser"], home.parent, timeout=OPEN_TIMEOUT_S)
    out = r.stdout + r.stderr
    assert "not running" not in out.lower()
    assert r.returncode == 0, out
    links = [m for m in (re.fullmatch(r"Dashboard: http://127\.0\.0\.1:(\d{1,5})/", line.strip())
                         for line in out.splitlines()) if m]
    assert len(links) == 1, out
    assert 1 <= int(links[0].group(1)) <= 65535
    for path in present:
        assert path.exists(), path
    assert proc.poll() is None


def test_r41_run_keeps_one_equity_line_per_utc_day(running):
    """R41: every UTC day has at most one equity_usd line and the day `run` started (or today) has exactly one."""
    running.wait_for(lambda: equity_lines(running.home), "equity_usd line")
    assert_one_equity_line_per_day(running.home, {running.started.date(), datetime.now(timezone.utc).date()})
    assert running.proc.poll() is None
