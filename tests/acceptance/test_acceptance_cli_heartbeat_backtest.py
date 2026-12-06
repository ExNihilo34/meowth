"""Acceptance tests for the heartbeat, the command line and the backtest (R23, R24, R-BT-1).

Commands run as `python -m meowth ...` with the project root as working directory, no keys,
DRY_RUN=1 and TRIUMVIRATE_SANDBOX=1. Nothing here uses the network.
"""
import json
import math
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meowth import heartbeat  # noqa: E402

REPORT_KEYS = ("cagr", "max_drawdown", "sharpe", "benchmark_cagr", "months", "final_value")


def cli_env():
    env = dict(os.environ)
    parts = [str(PROJECT_ROOT)]
    if env.get("PYTHONPATH"):
        parts.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(parts)
    env["DRY_RUN"] = "1"
    env["TRIUMVIRATE_SANDBOX"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    for name in ("DISCORD_BOT_TOKEN", "MEOWTH_DISCORD_CHANNEL_ID", "MEOWTH_OWNER_USER_ID"):
        env.pop(name, None)
    return env


def run_cli(*args, module="meowth", cwd=None, timeout=60):
    return subprocess.run(
        [sys.executable, "-m", module, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=str(cwd or PROJECT_ROOT),
        env=cli_env(),
    )


def fresh_home(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    return home


def parse_utc(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    assert parsed.tzinfo is not None, "the heartbeat timestamp must carry its UTC offset"
    assert parsed.utcoffset().total_seconds() == 0
    return parsed


def read_health(path):
    """The parsed health file, or None while it does not exist yet."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, PermissionError, json.JSONDecodeError):
        return None


def wait_for_health(process, path, seconds=20.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        data = read_health(path)
        if data is not None:
            return data
        if process.poll() is not None:
            break
        time.sleep(0.1)
    return read_health(path)


def stop_process(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


# ---------------------------------------------------------------------- heartbeat (R23)


def test_r23_write_once_writes_the_documented_json(tmp_path):
    """R23: write_once writes ts, timestamp (the same ISO-8601 UTC value), version and pid."""
    path = tmp_path / "health.json"
    before = datetime.now(timezone.utc)
    heartbeat.write_once(path, "1.0.0")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert {"ts", "timestamp", "version", "pid"} <= set(data)
    assert data["ts"] == data["timestamp"]
    assert data["version"] == "1.0.0"
    assert data["pid"] == os.getpid()
    stamp = parse_utc(data["ts"])
    assert abs((stamp - before).total_seconds()) < 120
    # The write is atomic: no temporary file is left next to the finished one.
    assert [p.name for p in tmp_path.iterdir()] == ["health.json"]


def test_r23_write_once_replaces_an_existing_file(tmp_path):
    """R23: write_once replaces the previous heartbeat with a complete JSON document."""
    path = tmp_path / "health.json"
    path.write_text("not json at all", encoding="utf-8")
    heartbeat.write_once(str(path), "0.9.0")
    heartbeat.write_once(str(path), "1.0.0")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == "1.0.0"
    assert data["ts"] == data["timestamp"]


@pytest.fixture(scope="module")
def running_agent(tmp_path_factory):
    """One `python -m meowth run` process shared by the two tests below."""
    base = tmp_path_factory.mktemp("run")
    home = base / "home"
    home.mkdir()
    log_path = base / "run-output.txt"
    with open(log_path, "w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "meowth", "run", "--home", str(home)],
            stdout=log,
            stderr=subprocess.STDOUT,
            cwd=str(PROJECT_ROOT),
            env=cli_env(),
        )
        try:
            health = wait_for_health(process, home / "health.json")
            yield {"home": home, "process": process, "health": health, "log": log_path}
        finally:
            stop_process(process)


def test_r23_run_writes_health_json_in_the_home_folder(running_agent):
    """R23: `python -m meowth run` writes health.json with the documented keys in the home folder."""
    health = running_agent["health"]
    output = running_agent["log"].read_text(encoding="utf-8", errors="replace")[-2000:]
    assert health is not None, "health.json did not appear within 20 seconds; output: " + output
    assert {"ts", "timestamp", "version", "pid"} <= set(health)
    assert health["ts"] == health["timestamp"]
    assert isinstance(health["pid"], int)
    parse_utc(health["ts"])


def test_r23_second_copy_for_the_same_home_exits_with_code_3(running_agent):
    """R23: a second `run` for a home that is already in use exits with code 3."""
    assert running_agent["health"] is not None, "the first copy never started"
    assert running_agent["process"].poll() is None, "the first copy is no longer running"
    try:
        second = run_cli("run", "--home", str(running_agent["home"]), timeout=25)
    except subprocess.TimeoutExpired:
        pytest.fail("the second copy kept running instead of exiting with code 3")
    assert second.returncode == 3
    assert running_agent["process"].poll() is None, "the second copy must not stop the first one"


# --------------------------------------------------------------------------- CLI (R24)


def test_r24_status_works_in_a_fresh_home(tmp_path):
    """R24: `status` in a fresh home folder exits 0 and reports practice mode."""
    result = run_cli("status", "--home", str(fresh_home(tmp_path)))
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip()
    assert "practice" in result.stdout.lower()
    assert "Traceback" not in result.stderr


def test_r24_rebalance_dry_run_works_in_a_fresh_home(tmp_path):
    """R24: `rebalance --dry-run` in a fresh home folder exits 0 without trading."""
    home = fresh_home(tmp_path)
    result = run_cli("rebalance", "--home", str(home), "--dry-run")
    assert result.returncode == 0, result.stderr
    assert "Traceback" not in result.stderr
    # Nothing was traded, so the same command plans the same orders again.
    again = run_cli("rebalance", "--home", str(home), "--dry-run")
    assert again.returncode == 0, again.stderr
    allowlist = ("SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "IEF", "GLD", "DBC", "VNQ")
    assert {s for s in allowlist if s in result.stdout} == {s for s in allowlist if s in again.stdout}
    status = run_cli("status", "--home", str(home))
    assert status.returncode == 0, status.stderr
    assert "practice" in status.stdout.lower()


def test_r24_liquidate_without_yes_sells_nothing(tmp_path):
    """R24: `liquidate` without --yes only reports; the account is unchanged afterwards."""
    home = fresh_home(tmp_path)
    before = run_cli("status", "--home", str(home))
    assert before.returncode == 0, before.stderr
    result = run_cli("liquidate", "--home", str(home))
    assert result.returncode == 0, result.stderr
    assert "Traceback" not in result.stderr
    one = run_cli("liquidate", "--home", str(home), "--symbol", "SPY")
    assert one.returncode == 0, one.stderr
    after = run_cli("status", "--home", str(home))
    assert after.returncode == 0, after.stderr
    assert "practice" in after.stdout.lower()


# --------------------------------------------------------------------- backtest (R-BT-1)


def test_r_bt_1_backtest_writes_report(tmp_path):
    """R-BT-1: `python -m meowth.backtest` writes backtest_report.json with the contract's metrics."""
    report_path = PROJECT_ROOT / "backtest_report.json"
    started = time.time()
    result = run_cli(module="meowth.backtest")
    assert result.returncode == 0, result.stderr
    assert report_path.is_file()
    assert report_path.stat().st_mtime >= started - 5, "backtest_report.json was not written by this run"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    for key in REPORT_KEYS:
        assert key in report, key
        value = report[key]
        assert isinstance(value, (int, float)) and not isinstance(value, bool), key
        assert math.isfinite(value), key


def test_r_bt_1_backtest_metrics_are_consistent(tmp_path):
    """R-BT-1: the reported numbers fit together (drawdown is a negative fraction, CAGR matches final value)."""
    result = run_cli(module="meowth.backtest")
    assert result.returncode == 0, result.stderr
    report = json.loads((PROJECT_ROOT / "backtest_report.json").read_text(encoding="utf-8"))
    assert -1.0 <= report["max_drawdown"] <= 0.0
    assert 200 <= report["months"] <= 286
    assert report["final_value"] > 0.0
    assert report["benchmark_cagr"] > -1.0
    years = report["months"] / 12.0
    assert report["final_value"] == pytest.approx((1.0 + report["cagr"]) ** years, rel=0.02)
