"""Meowth 1.11.0: the helper of Install_Meowth_v1.11.0.bat and Rollback_Meowth_v1.11.0.bat.

It starts nothing, stops nothing and never talks to Robinhood. Only `band` writes a file (config.toml).

    python release_tool_1110.py check
        every file of this code folder against docs/RELEASE_FILES_1.11.0.json; exit code 0 = all as built
    python release_tool_1110.py reports <home folder> <version>
        exit code 0 when <home folder>/health.json was written by that version
    python release_tool_1110.py signin <home folder>
        exit code 1 when the saved Robinhood sign-in has run out or runs out within 10 minutes (asked of
        Meowth's own login_watch, which prints and keeps nothing from the sign-in file); else 0
    python release_tool_1110.py band <home folder> <share>
        adds the line `rebalance_band = <share>` (the quiet rebalance, 1.11.0) to <home folder>/config.toml when
        the file has no such setting yet; a setting that is already there is left as it is. Exit code 0 = the
        file now holds the setting and still loads.

Standard library only for `check`, `reports` and `band`, so the Python of any earlier Meowth can run them.
"""
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

VERSION = "1.11.0"
LIST_NAME = "RELEASE_FILES_1.11.0.json"


def file_sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def check(folder) -> list:
    """The problems found, as plain sentences. An empty list means every listed file is as built."""
    folder = Path(folder)
    list_file = folder / "docs" / LIST_NAME
    try:
        listed = json.loads(list_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"the file list docs/{LIST_NAME} cannot be read ({type(exc).__name__})"]
    files = listed.get("files") if isinstance(listed, dict) else None
    if not isinstance(files, dict) or not files or listed.get("version") != VERSION:
        return [f"the file list docs/{LIST_NAME} is not the list of Meowth {VERSION}"]
    problems = []
    for name in sorted(files):
        path = folder / name
        if not path.is_file():
            problems.append(f"missing: {name}")
        elif file_sha256(path) != files[name]:
            problems.append(f"not as built: {name}")
    return problems


def reports(home, version) -> bool:
    """True when the heartbeat file in the home folder was written by `version`."""
    try:
        beat = json.loads((Path(home) / "health.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(beat, dict) and beat.get("version") == str(version)


def sign_in_minutes_left(home, now=None):
    """Minutes until the saved sign-in runs out (below 0: it has), or None when that cannot be told."""
    code = str(Path(__file__).resolve().parent.parent)
    if code not in sys.path:
        sys.path.insert(0, code)
    from meowth.login_watch import login_expiry

    expiry = login_expiry(Path(home) / "data")
    if expiry is None:
        return None
    return (expiry - (now or datetime.now(timezone.utc))).total_seconds() / 60.0


SIGN_IN_MARGIN_MINUTES = 10.0

BAND_COMMENT = (
    "\n# The quiet rebalance (Meowth 1.11.0, strategy iteration 1 of 2026-12-20): a share of the pot (0.01 = 1%).\n"
    "# A holding that is off its target by less than this is left alone: no trim is sold, and a top-up is bought\n"
    "# only from money that is really free. Leaving a position, a new holding and larger differences are traded\n"
    "# as always. 0.0 = every difference of min_trade_usd or more is traded (as before 1.11.0).\n"
)


def add_band(home, share) -> str:
    """Add rebalance_band to config.toml when it is not set. Returns 'added', 'kept' or raises ValueError."""
    import tomllib

    number = float(share)
    if not 0.0 <= number <= 0.25:
        raise ValueError("the share must be from 0.0 to 0.25")
    path = Path(home) / "config.toml"
    text = path.read_text(encoding="utf-8")
    settings = tomllib.loads(text)
    if "rebalance_band" in settings:
        return "kept"
    if any(isinstance(value, dict) for value in settings.values()):
        raise ValueError("config.toml has a [section]; the setting must be added by hand above it")
    new_text = text.rstrip("\n") + "\n" + BAND_COMMENT + f"rebalance_band = {number}\n"
    if tomllib.loads(new_text).get("rebalance_band") != number:
        raise ValueError("the new config.toml did not read back")
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(new_text, encoding="utf-8", newline="\n")
    temp.replace(path)
    return "added"


def main(argv) -> int:
    if len(argv) == 2 and argv[1] == "check":
        problems = check(Path(__file__).resolve().parent.parent)
        for line in problems[:20]:
            print("  " + line)
        if len(problems) > 20:
            print(f"  ... and {len(problems) - 20} more")
        print(f"Meowth {VERSION}: every file is as built." if not problems
              else f"Meowth {VERSION}: {len(problems)} file(s) are not as built. Nothing was changed.")
        return 1 if problems else 0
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
    if len(argv) == 4 and argv[1] == "band":
        try:
            done = add_band(argv[2], argv[3])
        except (OSError, ValueError) as exc:
            print(f"config.toml was not changed: {exc}")
            return 1
        print(f"config.toml: rebalance_band = {float(argv[3])} added." if done == "added"
              else "config.toml already has a rebalance_band setting; it was left as it is.")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
