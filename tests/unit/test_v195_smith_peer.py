"""tools/smith_peer.py: Smith goes onto the AGENT_PEERS line of .env and off again; nothing else in .env changes.
(The same file and tests ship with every agent that keeps AGENT_PEERS in .env.) Made by Claude 2026-11-28."""
import importlib.util
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve()
while not (ROOT / "tools" / "smith_peer.py").is_file():
    ROOT = ROOT.parent
spec = importlib.util.spec_from_file_location("smith_peer", ROOT / "tools" / "smith_peer.py")
sp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sp)

SMITH = "1580000000000000001"
PEERS = "Zapp=1562715696532693074,NineS=1563427933765378098,Key=1564195028811915327,Meowth=1570271772153086002"
ENV = (b"# keys\r\nDISCORD_BOT_TOKEN=abc.def.ghi\r\nAGENTS_CHANNEL_ID=1565921093632532612\r\n"
       b"AGENT_PEERS=" + PEERS.encode() + b"\r\nANTHROPIC_API_KEY=sk-ant-xyz\r\n")


def fleet(tmp_path, env=ENV, smith=SMITH):
    home = tmp_path / "AI Agent" / "Agent"
    home.mkdir(parents=True)
    (home / ".env").write_bytes(env)
    (tmp_path / "AI Agent" / "Smith").mkdir()
    if smith is not None:
        (tmp_path / "AI Agent" / "Smith" / "config.toml").write_text(
            f'[look]\nminutes = 2\n\n[rooms]\nenabled = true\nbot_id = "{smith}"\n', encoding="utf-8")
    return home


def others(data: bytes) -> list:
    return [line for line in data.splitlines(keepends=True) if not line.startswith(b"AGENT_PEERS")]


def test_add_changes_only_the_agent_peers_line(tmp_path):
    home = fleet(tmp_path)
    out = sp.add(str(home), stamp="T1")
    data = (home / ".env").read_bytes()
    assert out["changed"] and out["new"] == PEERS + f",Smith={SMITH}"
    assert b"AGENT_PEERS=" + PEERS.encode() + b",Smith=" + SMITH.encode() + b"\r\n" in data
    assert others(data) == others(ENV)                                   # every other line, CRLF included
    with zipfile.ZipFile(out["backup"]) as z:
        assert z.read(".env") == ENV
    assert sp.add(str(home))["changed"] is False                         # twice: no second entry
    assert data.count(b"Smith=") == 1


def test_remove_gives_the_line_back(tmp_path):
    home = fleet(tmp_path)
    sp.add(str(home), stamp="T1")
    assert sp.remove(str(home))["changed"]
    assert (home / ".env").read_bytes() == ENV
    assert sp.remove(str(home))["changed"] is False


def test_quotes_and_an_old_smith_entry(tmp_path):
    home = fleet(tmp_path, env=b'AGENT_PEERS="Zapp=1;Smith=2"\nX=1\n')
    sp.add(str(home), stamp="T1")
    assert (home / ".env").read_bytes() == b'AGENT_PEERS="Zapp=1,Smith=' + SMITH.encode() + b'"\nX=1\n'


def test_without_smiths_bot_nothing_is_changed(tmp_path):
    for smith in (None, "", "12"):
        home = fleet(tmp_path / str(smith), smith=smith)
        with pytest.raises(sp.Stop, match="setup_rooms_smith.bat"):
            sp.add(str(home))
        assert (home / ".env").read_bytes() == ENV
        assert not (home / "_backup_before_claude").exists()


def test_no_agent_peers_line_means_nothing_to_add_to(tmp_path):
    for env in (b"X=1\n", b"AGENT_PEERS=\nX=1\n"):
        home = fleet(tmp_path / str(len(env)), env=env)
        out = sp.add(str(home))
        assert not out["changed"] and "not set" in out["why"] and (home / ".env").read_bytes() == env


def test_the_command_line_never_prints_the_env_file(tmp_path):
    home = fleet(tmp_path)
    tool = str(ROOT / "tools" / "smith_peer.py")
    env = {k: v for k, v in os.environ.items() if k != "AGENT_PEERS"}
    for mode in ("check", "add", "remove"):
        out = subprocess.run([sys.executable, tool, mode, str(home)], capture_output=True, text=True, env=env,
                             timeout=60)
        assert out.returncode == 0, out.stdout + out.stderr
        assert "abc.def.ghi" not in out.stdout + out.stderr and "sk-ant" not in out.stdout + out.stderr
    assert (home / ".env").read_bytes() == ENV
