"""tools/release_tool.py and tools/build_release.py: what the install and rollback files rely on."""
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

import meowth

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools" / "release_tool.py"

spec = importlib.util.spec_from_file_location("release_tool", TOOL)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def _folder(tmp_path, files):
    files = {"meowth/__init__.py": '__version__ = "9.8.7"\n', **files}
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (tmp_path / "docs").mkdir(exist_ok=True)
    listed = {name: tool.file_sha256(tmp_path / name) for name in files}
    (tmp_path / tool.LIST_NAME).write_text(json.dumps({"version": "9.8.7", "files": listed}), encoding="utf-8")
    return tmp_path


def test_this_release_is_as_built_and_the_list_names_the_code():
    assert tool.check(ROOT) == []
    listed = json.loads((ROOT / tool.LIST_NAME).read_text(encoding="utf-8"))
    assert listed["version"] == meowth.__version__ == tool.version_of(ROOT)
    names = set(listed["files"])
    assert {"meowth/__init__.py", "meowth/engine.py", "meowth/desk/app.py", "meowth/data/monthly_closes.csv", "tools/release_tool.py"} <= names
    assert not any(".venv" in n or "__pycache__" in n or n.endswith(("health.json", ".pyc", ".env")) for n in names)


def test_the_bundled_price_history_is_not_hidden_from_git():
    """Up to 1.11.0 an ignore rule meant for private data also hid this file, so a fresh clone could not run."""
    if not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    assert subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", "meowth/data/monthly_closes.csv"]).returncode == 1
    for private in ("data/ledger.db", "home/data/x.json", ".env", "logs/meowth.log", "home/data/mcp_auth.json", "_local/x", "Backups/x.zip"):
        assert subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", private]).returncode == 0, private


def test_a_changed_a_missing_and_an_extra_file(tmp_path):
    folder = _folder(tmp_path, {"meowth/a.py": "one", "meowth/b.py": "two"})
    assert tool.check(folder) == []
    (folder / "extra.txt").write_text("not its business", encoding="utf-8")
    assert tool.check(folder) == []
    (folder / "meowth" / "a.py").write_text("one!", encoding="utf-8")
    (folder / "meowth" / "b.py").unlink()
    assert tool.check(folder) == ["not as built: meowth/a.py", "missing: meowth/b.py"]


def test_a_broken_or_foreign_list_fails_closed(tmp_path):
    assert "cannot be read" in tool.check(tmp_path)[0]
    folder = _folder(tmp_path, {})
    for text, words in (('{"version": "9.8.6", "files": {"a": "0"}}', "is not the list"), ('{"version": "9.8.7", "files": {}}', "is not the list"),
                        ("{not json", "cannot be read")):
        (folder / tool.LIST_NAME).write_text(text, encoding="utf-8")
        assert words in tool.check(folder)[0]


def _running(home, version="2.0.0", pid=None, dashboard_pid=None, started_after=5.0):
    pid = pid or os.getpid()
    (home / "data").mkdir(exist_ok=True)
    (home / "CURRENT").write_text("Meowth_v2.0.0\n", encoding="utf-8")
    (home / "health.json").write_text(json.dumps({"version": version, "pid": pid}), encoding="utf-8")
    started = datetime.fromtimestamp((home / "CURRENT").stat().st_mtime + started_after, timezone.utc).isoformat()
    (home / "data" / "dashboard.json").write_text(json.dumps({"port": 1, "pid": dashboard_pid or pid, "started": started}), encoding="utf-8")


def test_reports_is_true_only_for_a_version_that_finished_starting_and_lives(tmp_path):
    assert tool.reports(tmp_path, "2.0.0") is False
    _running(tmp_path)
    assert tool.reports(tmp_path, "2.0.0") is True and tool.reports(tmp_path, "1.11.0") is False
    _running(tmp_path, started_after=-5.0)  # it was already running before the switch
    assert tool.reports(tmp_path, "2.0.0") is False
    _running(tmp_path, dashboard_pid=os.getpid() + 1)  # the heartbeat is another process's
    assert tool.reports(tmp_path, "2.0.0") is False
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    _running(tmp_path, pid=gone.pid)  # it died without tidying up
    assert tool.reports(tmp_path, "2.0.0") is False
    _running(tmp_path)
    (tmp_path / "data" / "dashboard.json").unlink()  # the heartbeat began, but the start failed after it
    assert tool.reports(tmp_path, "2.0.0") is False
    for text in ('{"version": "2.0.', '["2.0.0"]', "{}"):
        _running(tmp_path)
        (tmp_path / "health.json").write_text(text, encoding="utf-8")
        assert tool.reports(tmp_path, "2.0.0") is False


def _sign_in(home, seconds, age_seconds=0.0):
    (home / "data").mkdir(exist_ok=True)
    auth = home / "data" / "mcp_auth.json"
    auth.write_text(json.dumps({"tokens": {"expires_in": seconds}}), encoding="utf-8")
    then = time.time() - age_seconds
    os.utime(auth, (then, then))


def test_exit_codes(tmp_path):
    def run(*args):
        return subprocess.run([sys.executable, "-B", str(TOOL), *args], capture_output=True, text=True)

    done = run("check")
    assert done.returncode == 0 and "every file is as built" in done.stdout
    assert run("reports", str(tmp_path), "2.0.0").returncode == 1
    assert run().returncode == 2 and run("apply", "x").returncode == 2
    assert "cannot be told" in run("signin", str(tmp_path)).stdout
    said = ""
    for seconds, age, code, words in ((7 * 86400, 0, 0, "more hours"), (3600, 3300, 1, "within minutes"), (3600, 7200, 1, "has run out")):
        _sign_in(tmp_path, seconds, age)
        answer = run("signin", str(tmp_path))
        assert answer.returncode == code and words in answer.stdout
        said += answer.stdout
    assert "expires_in" not in said


@pytest.mark.parametrize("name", ["Install_Meowth.bat.template", "Rollback_Meowth.bat.template"])
def test_the_install_files_jump_only_to_labels_they_have_and_touch_no_setting(name):
    text = (ROOT / "tools" / name).read_text(encoding="ascii")
    labels = {m.lower() for m in re.findall(r"^:(\w+)", text, re.M)}
    jumps = {m.lower() for m in re.findall(r"goto (\w+)", text)}
    assert jumps <= labels and labels <= jumps | {"end"}, (jumps - labels, labels - jumps)
    lines = [line for line in text.splitlines() if not line.startswith(("rem ", "echo "))]
    code = "\n".join(line for line in lines if " echo - v@VERSION@" not in line)
    for banned in ("config.toml", "LIVE_OK", ".env", "mcp_auth", "liquidate", "rebalance", "del ", "rmdir"):
        assert banned not in code, banned
