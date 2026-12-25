"""The helper of Install_Meowth.bat and Rollback_Meowth.bat, for every version from 2.0.0 on.

It starts nothing, stops nothing, never talks to Robinhood and never touches a home folder's settings.

    python release_tool.py check
        every file named in docs/RELEASE_FILES.json against its checksum; exit code 0 = all as built
    python release_tool.py reports <home folder> <version>
        exit code 0 when that version really runs: it finished starting after CURRENT was last written, its
        process is alive, and its heartbeat and its dashboard name that same process
    python release_tool.py signin <home folder>
        exit code 1 when the saved Robinhood sign-in has run out or runs out within 10 minutes (asked of
        Meowth's own login_watch, which prints and keeps nothing from the sign-in file); else 0
    python release_tool.py list
        for the builder: writes docs/RELEASE_FILES.json from the files git tracks

Standard library only, so the Python of any earlier Meowth can run it.
"""
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIST_NAME = "docs/RELEASE_FILES.json"
NOT_LISTED = {LIST_NAME, "backtest_report.json"}  # the second is written again by every backtest
SIGN_IN_MARGIN_MINUTES = 10.0


def version_of(folder) -> str:
    """The version a code folder says it is, read without running it."""
    text = (Path(folder) / "meowth" / "__init__.py").read_text(encoding="utf-8")
    found = re.search(r'^__version__ = "([0-9]+\.[0-9]+\.[0-9]+)"', text, re.M)
    if not found:
        raise ValueError("meowth/__init__.py names no version")
    return found.group(1)


def file_sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def check(folder) -> list:
    """The problems found, as plain sentences. An empty list means every listed file is as built."""
    folder = Path(folder)
    try:
        listed = json.loads((folder / LIST_NAME).read_text(encoding="utf-8"))
        version = version_of(folder)
    except (OSError, ValueError) as exc:
        return [f"the file list {LIST_NAME} cannot be read ({type(exc).__name__})"]
    files = listed.get("files") if isinstance(listed, dict) else None
    if not isinstance(files, dict) or not files or listed.get("version") != version:
        return [f"the file list {LIST_NAME} is not the list of Meowth {version}"]
    problems = []
    for name in sorted(files):
        path = folder / name
        if not path.is_file():
            problems.append(f"missing: {name}")
        elif file_sha256(path) != files[name]:
            problems.append(f"not as built: {name}")
    return problems


def write_list(folder) -> int:
    import subprocess

    folder = Path(folder)
    out = subprocess.run(["git", "-C", str(folder), "ls-files", "-z"], capture_output=True, check=True).stdout
    names = sorted(n for n in out.decode("utf-8").split("\0") if n and n not in NOT_LISTED)
    body = {"version": version_of(folder), "files": {n: file_sha256(folder / n) for n in names if (folder / n).is_file()}}
    (folder / LIST_NAME).write_bytes((json.dumps(body, indent=1) + "\n").encode("utf-8"))
    return len(body["files"])


def reports(home, version) -> bool:
    """True when `version` finished starting after the last switch and its process is alive.

    The heartbeat alone is not enough: it begins before the settings and the books are opened, and the file stays
    behind after a start that failed. data/dashboard.json is written last and removed on every orderly exit.
    """
    home = Path(home)
    try:
        beat = json.loads((home / "health.json").read_text(encoding="utf-8"))
        dashboard = json.loads((home / "data" / "dashboard.json").read_text(encoding="utf-8"))
        if beat["version"] != str(version) or beat["pid"] != dashboard["pid"]:
            return False
        started = datetime.fromisoformat(dashboard["started"]).timestamp()
        return started >= (home / "CURRENT").stat().st_mtime and process_alive(dashboard["pid"])
    except (OSError, ValueError, TypeError, KeyError):
        return False


def process_alive(pid) -> bool:
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    if sys.platform != "win32":
        import os

        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid)  # only the right to ask whether it still runs
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        return bool(kernel.GetExitCodeProcess(wintypes.HANDLE(handle), ctypes.byref(code))) and code.value == 259
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def sign_in_minutes_left(home, now=None):
    """Minutes until the saved sign-in runs out (below 0: it has), or None when that cannot be told."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from meowth.login_watch import login_expiry

    expiry = login_expiry(Path(home) / "data")
    if expiry is None:
        return None
    return (expiry - (now or datetime.now(timezone.utc))).total_seconds() / 60.0


def main(argv) -> int:
    if argv[1:] == ["check"]:
        problems, version = check(ROOT), version_of(ROOT)
        for line in problems[:20]:
            print("  " + line)
        if len(problems) > 20:
            print(f"  ... and {len(problems) - 20} more")
        print(f"Meowth {version}: every file is as built." if not problems
              else f"Meowth {version}: {len(problems)} file(s) are not as built. Nothing was changed.")
        return 1 if problems else 0
    if argv[1:] == ["list"]:
        print(f"{LIST_NAME}: {write_list(ROOT)} files")
        return 0
    if len(argv) == 4 and argv[1] == "reports":
        return 0 if reports(argv[2], argv[3]) else 1
    if len(argv) == 3 and argv[1] == "signin":
        left = sign_in_minutes_left(argv[2])
        if left is None:
            print("When the Robinhood sign-in runs out cannot be told from here; going on.")
            return 0
        if left < SIGN_IN_MARGIN_MINUTES:
            print("The saved Robinhood sign-in has run out." if left <= 0
                  else "The saved Robinhood sign-in runs out within minutes.")
            return 1
        print(f"The Robinhood sign-in is good for about {left / 60.0:.0f} more hours.")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
