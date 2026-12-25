import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from meowth import runner
from meowth.app import build_runtime
from meowth.config import load_config
from meowth.ledger import Ledger
from meowth.util import read_text_with_retry

ROOT = Path(__file__).resolve().parents[2]


def cli(*args, timeout=60):
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT), os.environ.get("PYTHONPATH", "")]),
           "DRY_RUN": "1", "TRIUMVIRATE_SANDBOX": "1", "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, "-m", "meowth", *args], capture_output=True, text=True, timeout=timeout,
                          cwd=str(ROOT), env=env)


def venv_launcher_in_use():
    """True when sys.executable is a Windows venv's python.exe: a launcher that runs the real interpreter as its
    child, so Popen.pid is the launcher's pid. The same check multiprocessing makes (popen_spawn_win32.WINENV)."""
    base = getattr(sys, "_base_executable", sys.executable)
    return os.name == "nt" and os.path.normcase(sys.executable) != os.path.normcase(base)


def windows_parent_pids():
    """{process id: parent process id} for every process on this Windows PC (standard library only)."""
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * wintypes.MAX_PATH),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    for step in (kernel32.Process32FirstW, kernel32.Process32NextW):
        step.argtypes = (wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
        step.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if snapshot is None or snapshot == wintypes.HANDLE(-1).value:  # INVALID_HANDLE_VALUE
        raise ctypes.WinError(ctypes.get_last_error())
    parents = {}
    try:
        entry = PROCESSENTRY32W(dwSize=ctypes.sizeof(PROCESSENTRY32W))
        found = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while found:
            parents[entry.th32ProcessID] = entry.th32ParentProcessID
            found = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return parents


def windows_child_gone(pid, parent, seconds):
    """Wait up to `seconds` for process `pid`, a child of `parent`, to end. True when it has ended."""
    deadline = time.monotonic() + seconds
    while windows_parent_pids().get(pid) == parent:  # Windows never re-parents, and `parent` is never reused here
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


def stop_run(process, home, meowth_pid):
    """Stop a `run` started by a test the polite way, so Meowth cleans up, and leave no Meowth process behind."""
    if process.poll() is None:
        if os.name == "nt":  # Popen.terminate() is TerminateProcess here: Meowth's clean-up would never run
            (home / "SHUTDOWN").write_text("stop", encoding="utf-8")  # the stop request restart_meowth.bat makes
        else:
            process.terminate()  # SIGTERM: Meowth ends its loop and cleans up
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=15)
    if os.name == "nt" and meowth_pid is not None and meowth_pid != process.pid:
        # A venv launcher ends its interpreter child through a job object; make sure it is really gone.
        if not windows_child_gone(meowth_pid, process.pid, 10):
            try:
                os.kill(meowth_pid, signal.SIGTERM)  # TerminateProcess on Windows
            except OSError:
                pass  # it ended in the meantime
            windows_child_gone(meowth_pid, process.pid, 5)


def test_status_in_a_fresh_home(tmp_path):
    home = tmp_path / "home"
    result = cli("status", "--home", str(home))
    assert result.returncode == 0, result.stderr
    out = result.stdout.lower()
    for word in ("mode", "practice", "cash", "invested", "equity", "lifetime income", "pending approvals", "300.00"):
        assert word in out
    assert load_config(home / "config.toml").mode == "practice" and (home / "data" / "ledger.db").is_file()
    assert cli("status", "--home", str(home)).returncode == 0
    book = Ledger(home / "data" / "ledger.db")
    assert book.cash_usd() == 300.0 and book.net_deposits_usd() == 300.0  # the practice deposit happened once
    book.close()


def test_rebalance_dry_run_prints_orders_and_trades_nothing(tmp_path):
    home = tmp_path / "home"
    result = cli("rebalance", "--home", str(home), "--dry-run")
    assert result.returncode == 0, result.stderr
    assert "DRY RUN" in result.stdout and "buy" in result.stdout
    book = Ledger(home / "data" / "ledger.db")
    assert book.cash_usd() == 300.0 and book.positions() == {}
    assert any(row["data"].get("dry_run") is True for row in book.activity())
    book.close()


def test_liquidate_without_yes_sells_nothing_and_bad_config_is_reported(tmp_path):
    home = tmp_path / "home"
    result = cli("liquidate", "--home", str(home))
    assert result.returncode == 0 and "Nothing was sold" in result.stdout
    assert cli("liquidate", "--home", str(home), "--symbol", "SPY").returncode == 0
    (home / "config.toml").write_text("pot_cap_usd = -1\n", encoding="utf-8")
    broken = cli("status", "--home", str(home))
    assert broken.returncode == 1 and "error" in broken.stdout.lower()
    assert cli().returncode == 2


def test_run_writes_health_and_refuses_a_second_copy(tmp_path):
    home = tmp_path / "home"
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT), os.environ.get("PYTHONPATH", "")]),
           "DRY_RUN": "1", "TRIUMVIRATE_SANDBOX": "1"}
    requests = home / "data" / "requests"
    requests.mkdir(parents=True)
    leftover = requests / ("0" * 32 + ".json")  # left by a command that was interrupted before this start
    leftover.write_text(json.dumps({"command": "liquidate", "symbol": None, "asked": "2026-01-01T00:00:00+00:00"}),
                        encoding="utf-8")
    first = subprocess.Popen([sys.executable, "-m", "meowth", "run", "--home", str(home)], cwd=str(ROOT), env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    meowth_pid = None  # the running Meowth's own pid: first.pid, or its child under a Windows venv launcher
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not (home / "data" / "dashboard.json").exists():
            assert first.poll() is None, first.stderr.read()
            time.sleep(0.1)
        health = json.loads(read_text_with_retry(home / "health.json"))
        assert set(health) == {"ts", "timestamp", "version", "pid"} and isinstance(health["pid"], int)
        meowth_pid = health["pid"]
        assert meowth_pid == int((home / "data" / "meowth.pid").read_text(encoding="utf-8"))
        assert meowth_pid == json.loads((home / "data" / "dashboard.json").read_text(encoding="utf-8"))["pid"]
        if meowth_pid != first.pid:  # only a Windows venv launcher runs the interpreter as a child process
            assert venv_launcher_in_use(), f"health.json names pid {meowth_pid}, the started process is {first.pid}"
            assert windows_parent_pids().get(meowth_pid) == first.pid, "Meowth is not the launcher's own child"
        second = cli("run", "--home", str(home))
        assert second.returncode == 3
        assert list(requests.iterdir()) == []  # G9: the request folder is cleared at start-up, nothing is answered
        assert cli("running", "--home", str(home)).returncode == 0  # G7: the restart script sees a live process
        opened = cli("open", "--home", str(home), "--no-browser")
        assert opened.returncode == 0 and "http://127.0.0.1:" in opened.stdout and "token" not in opened.stdout
        token = (home / "data" / "dashboard.token").read_text(encoding="utf-8").strip()
        shown = cli("open", "--home", str(home), "--no-browser", "--show-link")
        assert f"#token={token}" in shown.stdout and token not in opened.stdout
    finally:
        stop_run(first, home, meowth_pid)
    assert first.returncode == 0  # it stopped by itself and cleaned up (not ended by the fallback kill)
    assert cli("open", "--home", str(home), "--no-browser").returncode == 1  # stopped: nothing to open
    # As after a crash or a closed window: the file names the process that wrote it, which is gone.
    (home / "data" / "meowth.pid").write_text(str(meowth_pid), encoding="utf-8")
    assert cli("running", "--home", str(home)).returncode == 1 and not (home / "data" / "meowth.pid").exists()


def test_home_lock_is_exclusive(tmp_path):
    one, two = runner.HomeLock(tmp_path / "x.lock"), runner.HomeLock(tmp_path / "x.lock")
    assert one.acquire() is True and two.acquire() is False
    one.release()
    assert two.acquire() is True
    two.release()


def test_practice_deposit_happens_once_even_if_the_cap_changes(tmp_path):
    home = tmp_path / "home"
    build_runtime(home).close()
    (home / "config.toml").write_text("pot_cap_usd = 500.0\n", encoding="utf-8")
    runtime = build_runtime(home)
    assert runtime.ledger.cash_usd() == 300.0 and runtime.mode == "practice"
    runtime.close()


