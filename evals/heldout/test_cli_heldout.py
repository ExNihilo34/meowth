"""Held-out tests for the heartbeat, the command line and the backtest (R23, R24, R27, R-BT-1).

The project root comes from MEOWTH_PROJECT_ROOT, or else from the first sys.path entry that holds a
`meowth` folder. Commands run with no keys, DRY_RUN=1 and TRIUMVIRATE_SANDBOX=1, and never use the network.
"""
import csv
import json
import math
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

_ROOT = os.environ.get("MEOWTH_PROJECT_ROOT")
if _ROOT and _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from meowth import heartbeat  # noqa: E402

REPORT_KEYS = ("cagr", "max_drawdown", "sharpe", "benchmark_cagr", "months", "final_value")
ALLOWLIST = ("SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "IEF", "GLD", "DBC", "VNQ")


def project_root():
    configured = os.environ.get("MEOWTH_PROJECT_ROOT")
    if configured:
        return Path(configured).resolve()
    for entry in sys.path:
        candidate = Path(entry or ".").resolve()
        if (candidate / "meowth").is_dir():
            return candidate
    raise AssertionError("cannot find the project root: set MEOWTH_PROJECT_ROOT to the folder that holds `meowth`")


def cli_env():
    env = dict(os.environ)
    parts = [str(project_root())]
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
        cwd=str(cwd or project_root()),
        env=cli_env(),
    )


def parse_utc(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    assert parsed.tzinfo is not None
    assert parsed.utcoffset().total_seconds() == 0
    return parsed


def read_health(path):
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


def spaced_home(tmp_path):
    home = tmp_path / "My Meowth Home"
    home.mkdir()
    return home


def symbols_in(text):
    return {symbol for symbol in ALLOWLIST if symbol in text}


# ---------------------------------------------------------------------- heartbeat (R23)


def test_r23_write_once_leaves_only_the_finished_file(tmp_path):
    """R23: the atomic write leaves exactly the target file behind, holding one complete JSON document."""
    folder = tmp_path / "hb"
    folder.mkdir()
    path = folder / "health.json"
    for version in ("1.0.0", "1.0.1", "2.0.0-rc.1+build.7"):
        heartbeat.write_once(path, version)
        assert [p.name for p in folder.iterdir()] == ["health.json"]
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["version"] == version
        assert data["ts"] == data["timestamp"]
        assert data["pid"] == os.getpid()


def test_r23_heartbeat_time_is_current_utc_and_moves_forward(tmp_path):
    """R23: ts is an ISO-8601 UTC timestamp close to now, and a later write is never earlier."""
    path = tmp_path / "health.json"
    before = datetime.now(timezone.utc)
    heartbeat.write_once(str(path), "1.0.0")
    first = parse_utc(json.loads(path.read_text(encoding="utf-8"))["ts"])
    heartbeat.write_once(str(path), "1.0.0")
    second = parse_utc(json.loads(path.read_text(encoding="utf-8"))["ts"])
    after = datetime.now(timezone.utc)
    assert (before - first).total_seconds() < 2
    assert (second - after).total_seconds() < 2
    assert second >= first


def test_r23_heartbeat_holds_no_environment_secrets(tmp_path, monkeypatch):
    """R23: the heartbeat carries the documented fields, not tokens from the environment."""
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "heldout-secret-token-value-91c2")
    path = tmp_path / "health.json"
    heartbeat.write_once(path, "1.0.0")
    text = path.read_text(encoding="utf-8")
    assert "heldout-secret-token-value-91c2" not in text
    assert {"ts", "timestamp", "version", "pid"} <= set(json.loads(text))


@pytest.fixture(scope="module")
def running_agent(tmp_path_factory):
    base = tmp_path_factory.mktemp("heldout run")
    home = base / "My Meowth Home"
    home.mkdir()
    log_path = base / "run-output.txt"
    with open(log_path, "w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "meowth", "run", "--home", str(home)],
            stdout=log,
            stderr=subprocess.STDOUT,
            cwd=str(project_root()),
            env=cli_env(),
        )
        try:
            health = wait_for_health(process, home / "health.json")
            yield {"home": home, "process": process, "health": health, "log": log_path}
        finally:
            stop_process(process)


def test_r23_run_heartbeat_in_a_home_with_spaces(running_agent):
    """R23: `run` writes a valid health.json into a home folder whose path contains spaces."""
    health = running_agent["health"]
    output = running_agent["log"].read_text(encoding="utf-8", errors="replace")[-2000:]
    assert health is not None, "health.json did not appear within 20 seconds; output: " + output
    assert {"ts", "timestamp", "version", "pid"} <= set(health)
    assert health["ts"] == health["timestamp"]
    assert isinstance(health["version"], str) and health["version"]
    assert isinstance(health["pid"], int) and health["pid"] > 0
    stamp = parse_utc(health["ts"])
    assert abs((datetime.now(timezone.utc) - stamp).total_seconds()) < 300


def test_r23_every_further_copy_exits_with_code_3(running_agent):
    """R23: while one copy runs, each new `run` for the same home exits with code 3 and leaves it running."""
    assert running_agent["health"] is not None, "the first copy never started"
    for _ in range(2):
        assert running_agent["process"].poll() is None, "the first copy is no longer running"
        try:
            second = run_cli("run", "--home", str(running_agent["home"]), timeout=15)
        except subprocess.TimeoutExpired:
            pytest.fail("a further copy kept running instead of exiting with code 3")
        assert second.returncode == 3
    assert running_agent["process"].poll() is None
    assert read_health(running_agent["home"] / "health.json") is not None


def test_r23_running_copy_did_not_trade_or_stop_itself(running_agent):
    """R23: starting the agent in a fresh home creates no STOP file and no LIVE_OK file by itself."""
    assert running_agent["health"] is not None, "the first copy never started"
    assert not (running_agent["home"] / "STOP").exists()
    assert not (running_agent["home"] / "LIVE_OK").exists()


# --------------------------------------------------------------------------- CLI (R24)


def test_r24_status_in_a_home_with_spaces(tmp_path):
    """R24: `status` works for a fresh home folder whose path contains spaces."""
    result = run_cli("status", "--home", str(spaced_home(tmp_path)))
    assert result.returncode == 0, result.stderr
    assert "practice" in result.stdout.lower()
    assert "Traceback" not in result.stderr


def test_r24_status_can_be_repeated(tmp_path):
    """R24: asking for the status again and again keeps working and keeps reporting practice mode."""
    home = spaced_home(tmp_path)
    for _ in range(3):
        result = run_cli("status", "--home", str(home))
        assert result.returncode == 0, result.stderr
        assert "practice" in result.stdout.lower()


def test_r24_commands_do_not_need_the_project_folder_as_working_directory(tmp_path):
    """R24: status and rebalance --dry-run find the bundled price history from any working directory."""
    home = spaced_home(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    status = run_cli("status", "--home", str(home), cwd=elsewhere)
    assert status.returncode == 0, status.stderr
    plan = run_cli("rebalance", "--home", str(home), "--dry-run", cwd=elsewhere)
    assert plan.returncode == 0, plan.stderr
    assert "Traceback" not in plan.stderr


def test_r24_dry_run_rebalance_is_repeatable_and_leaves_no_trade(tmp_path):
    """R24: three dry-run rebalances in a row plan the same symbols: none of them traded."""
    home = spaced_home(tmp_path)
    outputs = []
    for _ in range(3):
        result = run_cli("rebalance", "--home", str(home), "--dry-run")
        assert result.returncode == 0, result.stderr
        outputs.append(symbols_in(result.stdout))
    assert outputs[0] == outputs[1] == outputs[2]
    assert not (home / "LIVE_OK").exists()
    assert not (home / "STOP").exists()


def test_r24_dry_run_rebalance_obeys_the_stop_file(tmp_path):
    """R24: with a STOP file in the home folder `rebalance --dry-run` still exits 0 and removes nothing."""
    home = spaced_home(tmp_path)
    (home / "STOP").write_text("", encoding="utf-8")
    result = run_cli("rebalance", "--home", str(home), "--dry-run")
    assert result.returncode == 0, result.stderr
    assert (home / "STOP").exists()
    status = run_cli("status", "--home", str(home))
    assert status.returncode == 0, status.stderr


def test_r24_liquidate_without_yes_only_reports(tmp_path):
    """R24: `liquidate` without --yes exits 0 for all positions and for one symbol, and changes no file flags."""
    home = spaced_home(tmp_path)
    for extra in ((), ("--symbol", "QQQ"), ("--symbol", "GLD")):
        result = run_cli("liquidate", "--home", str(home), *extra)
        assert result.returncode == 0, result.stderr
        assert "Traceback" not in result.stderr
    assert not (home / "STOP").exists()
    after = run_cli("status", "--home", str(home))
    assert after.returncode == 0, after.stderr
    assert "practice" in after.stdout.lower()


# ----------------------------------------------------------------------- live gate (R27)


def test_r27_live_ok_file_alone_does_not_leave_practice_mode(tmp_path):
    """R27: LIVE_OK without a live config and an agentic account: every command still says practice."""
    home = spaced_home(tmp_path)
    (home / "LIVE_OK").write_text("go", encoding="utf-8")
    status = run_cli("status", "--home", str(home))
    assert status.returncode == 0, status.stderr
    assert "practice" in status.stdout.lower()
    plan = run_cli("rebalance", "--home", str(home), "--dry-run")
    assert plan.returncode == 0, plan.stderr
    again = run_cli("status", "--home", str(home))
    assert again.returncode == 0, again.stderr
    assert "practice" in again.stdout.lower()


# --------------------------------------------------------------------- backtest (R-BT-1)


@pytest.fixture(scope="module")
def backtest_run(tmp_path_factory):
    """Run the backtest once in an empty working directory."""
    workdir = tmp_path_factory.mktemp("backtest cwd")
    result = run_cli(module="meowth.backtest", cwd=workdir)
    report_path = workdir / "backtest_report.json"
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else None
    return {"workdir": workdir, "result": result, "report": report}


def test_r_bt_1_report_is_written_into_the_current_working_directory(backtest_run):
    """R-BT-1: the report lands in the directory the command was started from."""
    result = backtest_run["result"]
    assert result.returncode == 0, result.stderr
    assert backtest_run["report"] is not None, "backtest_report.json was not written into the working directory"
    assert isinstance(backtest_run["report"], dict)


def test_r_bt_1_report_has_numeric_top_level_metrics(backtest_run):
    """R-BT-1: cagr, max_drawdown, sharpe, benchmark_cagr, months and final_value are finite top-level numbers."""
    report = backtest_run["report"]
    assert report is not None
    for key in REPORT_KEYS:
        assert key in report, key
        assert isinstance(report[key], (int, float)) and not isinstance(report[key], bool), key
        assert math.isfinite(report[key]), key
    assert -1.0 <= report["max_drawdown"] <= 0.0
    assert report["final_value"] > 0.0
    assert 200 <= report["months"] <= 286
    assert float(report["months"]).is_integer()


def test_r_bt_1_cagr_and_final_value_agree(backtest_run):
    """R-BT-1: final_value is what 1.0 grows to at the reported CAGR over the reported months."""
    report = backtest_run["report"]
    assert report is not None
    years = report["months"] / 12.0
    assert report["final_value"] == pytest.approx((1.0 + report["cagr"]) ** years, rel=0.02)
    assert (report["final_value"] > 1.0) == (report["cagr"] > 0.0)


def test_r_bt_1_benchmark_is_buy_and_hold_spy_over_the_same_months(backtest_run):
    """R-BT-1: benchmark_cagr equals the SPY column's growth over the last `months` rows of the bundled file."""
    report = backtest_run["report"]
    assert report is not None
    data_file = project_root() / "meowth" / "data" / "monthly_closes.csv"
    with open(data_file, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    spy = [float(row["SPY"]) for row in rows]
    months = int(round(report["months"]))
    assert len(spy) > months
    growth = spy[-1] / spy[-1 - months]
    expected = growth ** (12.0 / months) - 1.0
    assert report["benchmark_cagr"] == pytest.approx(expected, abs=2e-3)


def test_r_bt_1_backtest_is_deterministic(backtest_run, tmp_path):
    """R-BT-1: a second run in another directory, without the dry-run switches, gives the same numbers."""
    first = backtest_run["report"]
    assert first is not None
    env = cli_env()
    env.pop("DRY_RUN", None)
    env.pop("TRIUMVIRATE_SANDBOX", None)
    workdir = tmp_path / "second run"
    workdir.mkdir()
    result = subprocess.run(
        [sys.executable, "-m", "meowth.backtest"],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=str(workdir),
        env=env,
    )
    assert result.returncode == 0, result.stderr
    second = json.loads((workdir / "backtest_report.json").read_text(encoding="utf-8"))
    for key in REPORT_KEYS:
        assert second[key] == pytest.approx(first[key], rel=1e-9, abs=1e-12), key


def test_r_bt_1_backtest_leaves_the_bundled_data_untouched(backtest_run):
    """R-BT-1: the replay only reads the bundled price history; the file still has its documented columns."""
    assert backtest_run["result"].returncode == 0, backtest_run["result"].stderr
    data_file = project_root() / "meowth" / "data" / "monthly_closes.csv"
    with open(data_file, newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        rows = list(reader)
    assert header == ["date", "SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "IEF", "GLD", "DBC", "VNQ", "SHY"]
    assert rows[0][0].startswith("2003-01")
    assert rows[-1][0].startswith("2026-10")
    assert len(rows) >= 280
