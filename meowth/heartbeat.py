"""Heartbeat: writes <folder>/health.json so the fleet's deployer can tell Meowth is up.

Same file format as the fleet's shared helper: JSON keys ts, timestamp, version, pid.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .util import replace_with_retry

log = logging.getLogger(__name__)

HEALTH_FILE = "health.json"
DEFAULT_INTERVAL = 60.0


def write_once(path: str | os.PathLike, version: str) -> None:
    """Write one heartbeat to path through a temporary file and an atomic replace.

    A replace that Windows refuses (PermissionError) is retried 5 times, 50 ms apart; if it still
    fails, a warning is logged instead of raising (the next beat tries again).
    """
    path = Path(path)
    now = datetime.now(timezone.utc).isoformat()
    payload = {"ts": now, "timestamp": now, "version": str(version), "pid": os.getpid()}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        try:
            replace_with_retry(tmp, path)
        except PermissionError as exc:
            log.warning("Heartbeat file could not be replaced (%s); trying again at the next beat", type(exc).__name__)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:  # pragma: no cover - best effort cleanup
                pass


def start(
    folder: str | os.PathLike,
    version: str,
    interval: float = DEFAULT_INTERVAL,
    on_start: Callable[[str], None] | None = None,
    stop_event: threading.Event | None = None,
    alive: Callable[[], bool] | None = None,
    on_stale: Callable[[], None] | None = None,
) -> threading.Thread:
    """Start a daemon thread that writes <folder>/health.json every `interval` seconds.

    on_start, if given, is called once with "vX.Y.Z up". stop_event (optional) ends the loop.
    1.4.0: `alive`, if given, is asked before every beat. While it answers False the file is NOT
    refreshed, so a process whose main loop hangs stops looking healthy; `on_stale` is then called
    once (and again after a recovery and a new stall). An `alive` that raises counts as alive.
    """
    if isinstance(interval, bool):
        raise ValueError("interval must be a number of seconds")
    try:
        interval = float(interval)
    except (TypeError, ValueError) as exc:
        raise ValueError("interval must be a number of seconds") from exc
    if not math.isfinite(interval) or interval <= 0:
        raise ValueError("interval must be a finite number of seconds above zero")

    path = Path(folder) / HEALTH_FILE
    stopper = stop_event if stop_event is not None else threading.Event()

    def _loop() -> None:
        first = True
        stalled = False
        while not stopper.is_set():
            healthy = True
            if alive is not None:
                try:
                    healthy = bool(alive())
                except Exception as exc:  # a broken check must not silence a working Meowth
                    log.warning("Heartbeat liveness check failed (%s); beating anyway", type(exc).__name__)
            if not healthy:
                if not stalled:
                    stalled = True
                    log.error("The main loop has stopped making progress: the heartbeat is held back until it moves again")
                    if on_stale is not None:
                        try:
                            on_stale()
                        except Exception as exc:
                            log.warning("Heartbeat stall callback failed: %s", exc)
                stopper.wait(interval)
                continue
            if stalled:
                stalled = False
                log.warning("The main loop is moving again: the heartbeat resumes")
            try:
                write_once(path, version)
            except OSError as exc:
                log.warning("Heartbeat write failed: %s", exc)
            if first:
                first = False
                if on_start is not None:
                    try:
                        on_start(f"v{version} up")
                    except Exception as exc:  # the caller's own posting must not kill the heartbeat
                        log.warning("Heartbeat 'up' callback failed: %s", exc)
            stopper.wait(interval)

    thread = threading.Thread(target=_loop, name="meowth-heartbeat", daemon=True)
    thread.stop_event = stopper  # type: ignore[attr-defined]
    thread.start()
    return thread
