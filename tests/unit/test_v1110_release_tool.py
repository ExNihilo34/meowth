"""1.11.0: tools/release_tool_1110.py, the helper of the install and rollback files."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools" / "release_tool_1110.py"

spec = importlib.util.spec_from_file_location("release_tool_1110", TOOL)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def _folder(tmp_path, files):
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    listed = {name: tool.file_sha256(tmp_path / name) for name in files}
    (tmp_path / "docs").mkdir(exist_ok=True)
    (tmp_path / "docs" / tool.LIST_NAME).write_text(json.dumps({"version": "1.11.0", "files": listed}), encoding="utf-8")
    return tmp_path


def test_this_release_is_as_built_and_the_list_names_the_code():
    assert tool.check(ROOT) == []
    listed = json.loads((ROOT / "docs" / tool.LIST_NAME).read_text(encoding="utf-8"))
    assert listed["version"] == "1.11.0" == tool.VERSION
    names = set(listed["files"])
    assert {"meowth/__init__.py", "meowth/drift.py", "meowth/engine.py", "tools/release_tool_1110.py"} <= names
    assert not any(".venv" in n or "__pycache__" in n or n.endswith(("health.json", ".pyc")) for n in names)
    assert f"docs/{tool.LIST_NAME}" not in names


def test_a_changed_a_missing_and_an_extra_file(tmp_path):
    folder = _folder(tmp_path, {"meowth/a.py": "one", "meowth/b.py": "two"})
    assert tool.check(folder) == []
    (folder / ".venv").mkdir()
    (folder / ".venv" / "python.exe").write_text("copied later by the installer", encoding="utf-8")
    assert tool.check(folder) == []                    # what the list does not name is not its business
    (folder / "meowth" / "a.py").write_text("one!", encoding="utf-8")
    (folder / "meowth" / "b.py").unlink()
    assert tool.check(folder) == ["not as built: meowth/a.py", "missing: meowth/b.py"]


def test_a_broken_or_foreign_list_fails_closed(tmp_path):
    assert tool.check(tmp_path) and "cannot be read" in tool.check(tmp_path)[0]
    folder = _folder(tmp_path, {"meowth/a.py": "one"})
    list_file = folder / "docs" / tool.LIST_NAME
    list_file.write_text(json.dumps({"version": "1.10.1", "files": {"meowth/a.py": "0" * 64}}), encoding="utf-8")
    assert "is not the list" in tool.check(folder)[0]
    list_file.write_text(json.dumps({"version": "1.11.0", "files": {}}), encoding="utf-8")
    assert "is not the list" in tool.check(folder)[0]
    list_file.write_text("{not json", encoding="utf-8")
    assert "cannot be read" in tool.check(folder)[0]


def test_reports_reads_the_heartbeat_and_never_guesses(tmp_path):
    assert tool.reports(tmp_path, "1.11.0") is False                       # no heartbeat file
    beat = tmp_path / "health.json"
    beat.write_text('{"ts": "2026-12-11T10:00:00+00:00", "version": "1.10.2", "pid": 1}', encoding="utf-8")
    assert tool.reports(tmp_path, "1.11.0") is False and tool.reports(tmp_path, "1.10.2") is True
    beat.write_text('{"ts": "2026-12-11T10:00:00+00:00", "version": "1.11.0", "pid": 1}', encoding="utf-8")
    assert tool.reports(tmp_path, "1.11.0") is True
    beat.write_text('{"version": "1.10.', encoding="utf-8")                 # caught half-written
    assert tool.reports(tmp_path, "1.11.0") is False
    beat.write_text('["1.11.0"]', encoding="utf-8")
    assert tool.reports(tmp_path, "1.11.0") is False


def _sign_in(home, seconds, age_seconds=0.0):
    import os
    import time

    data = home / "data"
    data.mkdir(exist_ok=True)
    auth = data / "mcp_auth.json"
    auth.write_text(json.dumps({"tokens": {"expires_in": seconds}}), encoding="utf-8")
    then = time.time() - age_seconds
    os.utime(auth, (then, then))


def test_sign_in_time_left_comes_from_meowths_own_login_watch(tmp_path):
    assert tool.sign_in_minutes_left(tmp_path) is None                      # no sign-in file: cannot be told
    _sign_in(tmp_path, 7 * 24 * 3600)
    assert 7 * 24 * 60 - 1 < tool.sign_in_minutes_left(tmp_path) <= 7 * 24 * 60
    _sign_in(tmp_path, 3600, age_seconds=7200)
    assert tool.sign_in_minutes_left(tmp_path) < 0                          # ran out an hour ago
    (tmp_path / "data" / "mcp_auth.json").write_text("{broken", encoding="utf-8")
    assert tool.sign_in_minutes_left(tmp_path) is None


def test_exit_codes(tmp_path):
    def run(*args):
        return subprocess.run([sys.executable, "-B", str(TOOL), *args], capture_output=True, text=True)

    done = run("check")
    assert done.returncode == 0 and "every file is as built" in done.stdout
    assert run("reports", str(tmp_path), "1.11.0").returncode == 1
    (tmp_path / "health.json").write_text('{"version": "1.11.0"}', encoding="utf-8")
    assert run("reports", str(tmp_path), "1.11.0").returncode == 0
    assert run().returncode == 2 and run("apply", "x").returncode == 2
    unknown = run("signin", str(tmp_path))
    assert unknown.returncode == 0 and "cannot be told" in unknown.stdout
    _sign_in(tmp_path, 7 * 24 * 3600)
    good = run("signin", str(tmp_path))
    assert good.returncode == 0 and "more hours" in good.stdout
    _sign_in(tmp_path, 3600, age_seconds=3600 - 300)                        # five minutes left
    soon = run("signin", str(tmp_path))
    assert soon.returncode == 1 and "within minutes" in soon.stdout
    _sign_in(tmp_path, 3600, age_seconds=7200)
    out = run("signin", str(tmp_path))
    assert out.returncode == 1 and "has run out" in out.stdout
    assert "expires_in" not in (unknown.stdout + good.stdout + soon.stdout + out.stdout)


def test_the_tool_writes_nothing_but_config_toml_and_starts_nothing():
    source = TOOL.read_text(encoding="utf-8")
    assert source.count("write_text") == 1 and 'path = Path(home) / "config.toml"' in source   # the `band` step only
    for word in ("write_bytes", "unlink", "rmtree", "subprocess", "os.system", "socket", "urllib",
                 "mcp", "call_tool", "connect("):
        assert word not in source, word
    assert '"w"' not in source and "'w'" not in source


def test_band_adds_the_setting_once_and_keeps_an_owners_value(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('mode = "practice"\ntop_n = 2\nallowlist = [\n    "SPY", "QQQ",\n]\n', encoding="utf-8")
    assert tool.add_band(tmp_path, "0.01") == "added"
    import tomllib
    read = tomllib.loads(config.read_text(encoding="utf-8"))
    assert read == {"mode": "practice", "top_n": 2, "allowlist": ["SPY", "QQQ"], "rebalance_band": 0.01}
    assert tool.add_band(tmp_path, "0.05") == "kept"                      # never overwrites what is there
    assert tomllib.loads(config.read_text(encoding="utf-8"))["rebalance_band"] == 0.01
    sys.path.insert(0, str(ROOT))
    from meowth.config import load_config
    cfg = load_config(config)
    cfg.validate()
    assert cfg.rebalance_band == 0.01


def test_band_refuses_a_share_out_of_range_and_a_file_with_a_section(tmp_path):
    import pytest
    config = tmp_path / "config.toml"
    config.write_text('mode = "practice"\n', encoding="utf-8")
    with pytest.raises(ValueError):
        tool.add_band(tmp_path, "0.5")
    config.write_text('mode = "practice"\n[extra]\nx = 1\n', encoding="utf-8")
    before = config.read_text(encoding="utf-8")
    with pytest.raises(ValueError):
        tool.add_band(tmp_path, "0.01")
    assert config.read_text(encoding="utf-8") == before
