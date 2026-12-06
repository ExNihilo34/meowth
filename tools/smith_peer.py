"""Adds Smith to (or takes Smith out of) the AGENT_PEERS line of an agent's .env file. Made by Claude 2026-11-28.

AGENT_PEERS lists the Discord bot ids of the agents in #break_room ("Zapp=<id>,NineS=<id>,Key=<id>,Meowth=<id>").
The shared roundtable.py (revision 3 and later) knows Smith, but an agent only hears a bot that is on this list.

    python smith_peer.py check  <agent home folder>    exit 0 when Smith's bot id can be found (changes nothing)
    python smith_peer.py add    <agent home folder>    Smith=<id> at the end of AGENT_PEERS (an old Smith entry is
                                                       replaced); a zip of .env is written first
    python smith_peer.py remove <agent home folder>    the Smith entry out of AGENT_PEERS again

Smith's bot id comes from <AI Agent>\\Smith\\config.toml, [rooms] bot_id (written by setup_rooms_smith.bat). Only the
AGENT_PEERS line changes: every other line of .env stays byte for byte as it is (line endings too), and nothing of
it is printed. Standard library only."""
import os
import re
import sys
import time
import zipfile

ID = re.compile(r"^\d{15,22}$")
LINE = re.compile(rb"^(\s*(?:export\s+)?AGENT_PEERS\s*=\s*)(.*?)(\s*)$")


class Stop(Exception):
    """A reason, in plain words, why nothing was changed."""


def _read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8-sig") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return ""


def fleet_folder(home: str) -> str:
    """C:\\AI Agent for C:\\AI Agent\\Meowth (an agent's home folder sits directly in the fleet folder)."""
    return os.path.dirname(os.path.abspath(home))


def smith_bot_id(home: str) -> str:
    text = _read_text(os.path.join(fleet_folder(home), "Smith", "config.toml"))
    if not text:
        return ""
    value = ""
    try:
        import tomllib
        value = str((tomllib.loads(text).get("rooms") or {}).get("bot_id") or "").strip()
    except Exception:
        section = ""
        for line in text.splitlines():
            head = re.match(r"^\s*\[([^\]]+)\]", line)
            if head:
                section = head.group(1).strip()
                continue
            m = re.match(r'^\s*bot_id\s*=\s*"?(\d+)"?\s*(#.*)?$', line)
            if section == "rooms" and m:
                value = m.group(1)
    return value if ID.match(value) else ""


def split_peers(text: str) -> list:
    return [p.strip() for p in re.split(r"[,;]", text or "") if p.strip()]


def peer_name(entry: str) -> str:
    return entry.split("=", 1)[0].strip().lower()


def with_smith(text: str, bot_id: str) -> str:
    kept = [p for p in split_peers(text) if peer_name(p) != "smith"]
    return ",".join(kept + [f"Smith={bot_id}"])


def without_smith(text: str) -> str:
    return ",".join(p for p in split_peers(text) if peer_name(p) != "smith")


def _unquote(raw: bytes):
    """(value, quote) of a .env value: AGENT_PEERS="a,b" keeps its quotes when written back."""
    value = raw.strip()
    for q in (b'"', b"'"):
        if len(value) >= 2 and value[:1] == q and value[-1:] == q:
            return value[1:-1], q
    return value, b""


def _lines(path: str) -> list:
    with open(path, "rb") as f:
        return f.read().splitlines(keepends=True)


def peers_in(path: str):
    """(index of the AGENT_PEERS line or None, its value as text). The last such line wins, as in a .env loader."""
    found, value = None, ""
    for i, line in enumerate(_lines(path)):
        body = line.rstrip(b"\r\n")
        m = LINE.match(body)
        if m:
            found, value = i, _unquote(m.group(2))[0].decode("utf-8", "replace")
    return found, value


def _rewrite(path: str, change) -> tuple:
    """Apply change(old_value) -> new_value to the AGENT_PEERS line; returns (old, new). Writes only on a change."""
    lines = _lines(path)
    index, old = peers_in(path)
    if index is None:
        return None, None
    new = change(old)
    if new == old:
        return old, new
    body = lines[index].rstrip(b"\r\n")
    ending = lines[index][len(body):]
    m = LINE.match(body)
    _value, quote = _unquote(m.group(2))
    lines[index] = m.group(1) + quote + new.encode("utf-8") + quote + m.group(3) + ending
    tmp = path + ".smith.tmp"
    with open(tmp, "wb") as f:
        f.write(b"".join(lines))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    if peers_in(path)[1] != new:
        raise Stop("The .env file did not read back the same after saving. Tell Claude.")
    return old, new


def backup(home: str, path: str, stamp: str) -> str:
    folder = os.path.join(home, "_backup_before_claude", f"smith_peer_{stamp}")
    os.makedirs(folder, exist_ok=True)
    out = os.path.join(folder, "env_before_smith_peer.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(path, ".env")
    with zipfile.ZipFile(out) as z:
        if z.testzip() or z.namelist() != [".env"]:
            raise Stop("The backup of .env did not check out. Nothing was changed.")
    return out


def add(home: str, env: str = None, stamp: str = None) -> dict:
    home = os.path.abspath(home)
    path = env or os.path.join(home, ".env")
    bot_id = smith_bot_id(home)
    if not bot_id:
        raise Stop("Smith's Discord bot is not set up yet. First run setup_rooms_smith.bat in C:\\AI Agent\\Smith, "
                   "then run this file again. Nothing was changed.")
    if not os.path.isfile(path):
        raise Stop(f"There is no .env file in {home}. Nothing was changed.")
    index, old = peers_in(path)
    if index is None or not split_peers(old):
        return {"changed": False, "why": "AGENT_PEERS is not set in .env, so #break_room is off for this agent; "
                "nothing to add Smith to", "bot_id": bot_id}
    if with_smith(old, bot_id) == old:
        return {"changed": False, "why": "Smith is already on AGENT_PEERS", "bot_id": bot_id}
    zip_path = backup(home, path, stamp or time.strftime("%Y-%m-%d_%H%M%S"))
    old, new = _rewrite(path, lambda v: with_smith(v, bot_id))
    return {"changed": True, "bot_id": bot_id, "backup": zip_path, "old": old, "new": new}


def remove(home: str, env: str = None) -> dict:
    path = env or os.path.join(os.path.abspath(home), ".env")
    if not os.path.isfile(path):
        return {"changed": False, "why": "no .env file"}
    old, new = _rewrite(path, without_smith)
    return {"changed": old is not None and old != new}


def main(argv) -> int:
    if len(argv) not in (3, 4) or argv[1] not in ("check", "add", "remove"):
        print("use: python smith_peer.py check|add|remove <agent home folder> [.env file]")
        return 2
    mode, home = argv[1], os.path.abspath(argv[2])
    env = argv[3] if len(argv) == 4 else None
    try:
        if mode == "check":
            bot_id = smith_bot_id(home)
            if not bot_id:
                print("Smith's Discord bot is not set up yet: run setup_rooms_smith.bat in C:\\AI Agent\\Smith first.")
                return 1
            return 0
        if mode == "add":
            out = add(home, env)
            if out["changed"]:
                print(f"AGENT_PEERS now includes Smith={out['bot_id']} (a copy of the old .env: {out['backup']}).")
            else:
                print(f"AGENT_PEERS was not changed: {out['why']}.")
            if os.environ.get("AGENT_PEERS", "").strip():
                print("Note: AGENT_PEERS is also set as a Windows environment variable, which wins over .env. "
                      "Add ,Smith=" + out["bot_id"] + " to that one too, or tell Claude.")
            return 0
        out = remove(home, env)
        print("Smith was taken out of AGENT_PEERS." if out["changed"] else "Smith was not on AGENT_PEERS.")
        return 0
    except Stop as e:
        print(str(e))
        return 1
    except OSError as e:
        print(f"The .env file could not be changed ({type(e).__name__}). Nothing was changed. Close any program "
              "that has it open and run this file again.")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
