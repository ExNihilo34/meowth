"""How much of the owner's money each trading agent may use: what is really in its own account.

This file is the same, byte for byte, in every agent that trades. It stands on its own (standard
library only) and keeps its files in the chat budget's folder. It never talks to a broker and never moves money: each
agent tells it what its own account holds, and it answers with that agent's limit.

    C:\\AI Agent\\fleet\\allocation_settings.json   the owner's: the basis, optional ceilings, and shares
    C:\\AI Agent\\fleet\\allocation_state.json      what each agent last reported (live mode only)
    C:\\AI Agent\\fleet\\allocation.lock            the lock file (empty)

Rules, in plain words:
  * capital = an agent's own buying power + the value of what that agent itself holds.
  * basis "own_account" (the default since revision 2: the agents trade from separate accounts, so
    a split between them decides nothing): limit = this agent's own capital, all of it. The shares
    and the other agents' reports are not used.
  * basis "shared_pool" (revision 1's rule, kept for an owner who wants a mix): pool = this agent's
    capital + the other agents' reported capital (live reports younger than STALE_SECONDS only; with
    no fresh report the pool is this agent's capital alone); limit = share x pool, never more than
    this agent's own capital (no agent can spend another account's money).
  * Either way the limit is never more than the owner's ceiling when one is set.
  * Fail closed: unreadable settings, or a capital figure that is missing or not a finite number,
    give None. The caller then keeps its own fixed limit; nothing here can raise a limit on a guess.
  * In a test or dry run nothing is ever written to the real folder (see `rehearsing`).
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import Any, Iterator


REVISION = 2
AGENTS = ("Meowth", "Zapp")
DEFAULT_SHARES = {"Meowth": 0.70, "Zapp": 0.30}   # used by the "shared_pool" basis only
BASES = ("own_account", "shared_pool")
DEFAULT_BASIS = "own_account"                     # also for a settings file written before revision 2
STALE_SECONDS = 36 * 3600.0
SETTINGS_FILE = "allocation_settings.json"
STATE_FILE = "allocation_state.json"
LOCK_FILE = "allocation.lock"
SOURCES = ("fixed", "buying_power")
DEFAULT_FOLDER = r"C:\AI Agent\fleet"   # the fleet's shared folder: the same one the chat budget uses
FOLDER_ENV = "FLEET_BUDGET_DIR"          # ... and the same override, so both sets of files always sit together
LOCK_TRIES = 40
LOCK_WAIT_SECONDS = 0.05


class AllocationBusy(OSError):
    """The lock could not be taken in time (another agent is writing, or Windows refuses access)."""


def shared_folder() -> Path:
    """Where the shared files live: FLEET_BUDGET_DIR when set, else C:\\AI Agent\\fleet."""
    return Path(os.environ.get(FOLDER_ENV) or DEFAULT_FOLDER)


@contextlib.contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    """Hold an exclusive lock on `path` across processes (msvcrt on Windows, fcntl elsewhere)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = None
    for _attempt in range(LOCK_TRIES):
        try:
            handle = open(path, "a+b")
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            if handle is not None:
                handle.close()
                handle = None
            time.sleep(LOCK_WAIT_SECONDS)
    if handle is None:
        raise AllocationBusy(f"{path.name} is locked by another program")
    try:
        yield
    finally:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        handle.close()



def rehearsing() -> bool:
    """True in a test run, a dry run or the build sandbox: the real folder must not be written."""
    return ("pytest" in sys.modules or os.environ.get("DRY_RUN") == "1"
            or os.environ.get("TRIUMVIRATE_SANDBOX") == "1")


def _real_folder(folder: Path) -> bool:
    try:
        return Path(folder).resolve() == Path(DEFAULT_FOLDER).resolve()
    except OSError:
        return True  # cannot tell: treat it as the real one


def _money(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return None
    return float(value)


def _folder(folder: str | os.PathLike | None) -> Path:
    return Path(folder) if folder is not None else shared_folder()


def clean_shares(raw: Any) -> dict[str, float] | None:
    """Shares per agent, each 0..1, scaled down together when they add up to more than 1.

    Missing agents get their default. None when the value is not this module's shape.
    """
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        return None
    shares: dict[str, float] = {}
    for agent in AGENTS:
        value = raw.get(agent, DEFAULT_SHARES[agent])
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            return None
        shares[agent] = min(1.0, max(0.0, float(value)))
    total = sum(shares.values())
    if total > 1.0:
        shares = {agent: value / total for agent, value in shares.items()}
    return shares


def clean_ceilings(raw: Any) -> dict[str, float | None] | None:
    """Ceiling in dollars per agent; None means "no ceiling". None overall when the shape is wrong."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        return None
    ceilings: dict[str, float | None] = {}
    for agent in AGENTS:
        value = raw.get(agent)
        if value is None:
            ceilings[agent] = None
            continue
        amount = _money(value)
        if amount is None:
            return None
        ceilings[agent] = amount
    return ceilings


def clean_basis(raw: Any) -> str | None:
    """The basis as one of BASES; a missing value is the default. None for anything else."""
    if raw is None:
        return DEFAULT_BASIS
    return raw if isinstance(raw, str) and raw in BASES else None


def read_settings(folder: str | os.PathLike | None = None) -> dict:
    """{"basis", "shares", "ceilings_usd", "exists", "readable"}. A missing file is the defaults (readable)."""
    path = _folder(folder) / SETTINGS_FILE
    defaults = {"basis": DEFAULT_BASIS, "shares": dict(DEFAULT_SHARES),
                "ceilings_usd": {agent: None for agent in AGENTS}}
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return {**defaults, "exists": False, "readable": True}
    except OSError:
        return {**defaults, "exists": True, "readable": False}
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        data = None
    shares = clean_shares(data.get("shares")) if isinstance(data, dict) else None
    ceilings = clean_ceilings(data.get("ceilings_usd")) if isinstance(data, dict) else None
    basis = clean_basis(data.get("basis")) if isinstance(data, dict) else None
    if shares is None or ceilings is None or basis is None:
        return {**defaults, "exists": True, "readable": False}  # an unknown basis is never guessed
    return {"basis": basis, "shares": shares, "ceilings_usd": ceilings, "exists": True, "readable": True}


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def write_settings(shares: Any, ceilings_usd: Any, folder: str | os.PathLike | None = None,
                   basis: Any = DEFAULT_BASIS) -> dict:
    """Store the owner's choice (cleaned). Raises ValueError for a wrong shape, OSError when it cannot be written."""
    where = _folder(folder)
    clean_s, clean_c = clean_shares(shares), clean_ceilings(ceilings_usd)
    if clean_s is None or clean_c is None:
        raise ValueError("shares must be numbers per agent and ceilings dollars or null")
    if not isinstance(basis, str) or basis not in BASES:
        raise ValueError(f"basis must be one of {BASES}")
    if rehearsing() and _real_folder(where):
        raise OSError("a test or dry run may not write the real allocation settings")
    data = {"revision": REVISION, "basis": basis, "shares": {a: round(v, 6) for a, v in clean_s.items()},
            "ceilings_usd": clean_c, "updated": time.strftime("%Y-%m-%dT%H:%M:%S")}
    where.mkdir(parents=True, exist_ok=True)
    with _file_lock(where / LOCK_FILE):
        _write_json(where / SETTINGS_FILE, data)
    return data


def read_state(folder: str | os.PathLike | None = None) -> dict[str, dict]:
    """What each agent last reported: {agent: {capital_usd, buying_power_usd, mode, ts}}; {} when unreadable."""
    try:
        data = json.loads((_folder(folder) / STATE_FILE).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return {}
    agents = data.get("agents") if isinstance(data, dict) else None
    if not isinstance(agents, dict):
        return {}
    clean: dict[str, dict] = {}
    for name, entry in agents.items():
        if name not in AGENTS or not isinstance(entry, dict):
            continue
        capital, power, stamp = _money(entry.get("capital_usd")), _money(entry.get("buying_power_usd")), _money(entry.get("ts"))
        if capital is None or power is None or stamp is None or not isinstance(entry.get("mode"), str):
            continue
        clean[name] = {"capital_usd": capital, "buying_power_usd": power, "mode": entry["mode"], "ts": stamp}
    return clean


def publish(agent: str, capital_usd: Any, buying_power_usd: Any, mode: str,
            folder: str | os.PathLike | None = None, now: float | None = None) -> bool:
    """Record this agent's own capital for the others. Live mode only; False when nothing was written."""
    capital, power = _money(capital_usd), _money(buying_power_usd)
    where = _folder(folder)
    if agent not in AGENTS or mode != "live" or capital is None or power is None:
        return False
    if rehearsing() and _real_folder(where):
        return False
    stamp = float(now) if now is not None else time.time()
    try:
        where.mkdir(parents=True, exist_ok=True)
        with _file_lock(where / LOCK_FILE):
            agents = read_state(where)
            agents[agent] = {"capital_usd": round(capital, 2), "buying_power_usd": round(power, 2), "mode": mode, "ts": stamp}
            _write_json(where / STATE_FILE, {"revision": REVISION, "agents": agents})
    except OSError:
        return False
    return True


def limit_for(agent: str, own_capital_usd: Any, now: float | None = None,
              folder: str | os.PathLike | None = None) -> tuple[float | None, str]:
    """(this agent's money limit in dollars, one line saying how it was reached).

    None means "no answer": the caller keeps its own fixed limit.
    """
    capital = _money(own_capital_usd)
    if agent not in AGENTS:
        return None, f"{agent} is not a trading agent this file knows"
    if capital is None:
        return None, "this agent's own capital is unknown, so the fixed limit stays"
    settings = read_settings(folder)
    if not settings["readable"]:
        return None, f"{SETTINGS_FILE} cannot be read, so the fixed limit stays"
    ceiling = settings["ceilings_usd"][agent]
    if settings["basis"] == "own_account":
        limit, parts = capital, ["all of this account's own money"]
        if ceiling is not None and limit > ceiling:
            limit = ceiling
            parts.append(f"held to your ceiling of ${ceiling:,.2f}")
        limit = max(0.0, math.floor(limit * 100.0) / 100.0)
        return limit, f"${limit:,.2f}: " + ", ".join(parts)
    stamp = float(now) if now is not None else time.time()
    pool, counted = capital, []
    for other, entry in read_state(folder).items():
        age = stamp - entry["ts"]
        if other != agent and entry["mode"] == "live" and 0 <= age <= STALE_SECONDS:
            pool += entry["capital_usd"]
            counted.append(other)
    share = settings["shares"][agent]
    limit = min(share * pool, capital)
    parts = [f"{share:.0%} of ${pool:,.2f}" + (f" (with {', '.join(counted)})" if counted else " (own account only)")]
    if share * pool > capital:
        parts.append(f"held to this account's own ${capital:,.2f}")
    if ceiling is not None and limit > ceiling:
        limit = ceiling
        parts.append(f"held to your ceiling of ${ceiling:,.2f}")
    limit = max(0.0, math.floor(limit * 100.0) / 100.0)
    return limit, f"${limit:,.2f}: " + ", ".join(parts)


def view(folder: str | os.PathLike | None = None, now: float | None = None) -> dict:
    """For status pages: the settings and, per agent, the last report, its age and the limit it gives."""
    stamp = float(now) if now is not None else time.time()
    settings, state = read_settings(folder), read_state(folder)
    agents: dict[str, dict] = {}
    for agent in AGENTS:
        entry = state.get(agent)
        row: dict[str, Any] = {"share": settings["shares"][agent], "ceiling_usd": settings["ceilings_usd"][agent],
                               "capital_usd": None, "buying_power_usd": None, "age_seconds": None, "fresh": False,
                               "limit_usd": None, "explanation": "no live report yet"}
        if entry is not None:
            age = stamp - entry["ts"]
            row.update(capital_usd=entry["capital_usd"], buying_power_usd=entry["buying_power_usd"],
                       age_seconds=max(0.0, age), fresh=entry["mode"] == "live" and 0 <= age <= STALE_SECONDS)
            row["limit_usd"], row["explanation"] = limit_for(agent, entry["capital_usd"], stamp, folder)
        agents[agent] = row
    return {"readable": settings["readable"], "exists": settings["exists"], "basis": settings["basis"],
            "agents": agents}
