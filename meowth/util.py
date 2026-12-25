"""Small shared helpers: environment flags, time, money conversion, atomic file writes.

Nothing in this module touches the network or reads secrets.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import time
from datetime import datetime, timezone
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping

MICRO = 1_000_000
_TRUE = {"1", "true", "yes", "on"}


def env_flag(name: str, env: Mapping[str, str] | None = None) -> bool:
    """True when the environment variable `name` is set to 1/true/yes/on."""
    source = os.environ if env is None else env
    return str(source.get(name, "")).strip().lower() in _TRUE


def dry_run_env() -> bool:
    """True when DRY_RUN is set: nothing may reach a broker or a messaging service."""
    return env_flag("DRY_RUN")


def sandbox_env() -> bool:
    """True when the Triumvirate test sandbox flag is set."""
    return env_flag("TRIUMVIRATE_SANDBOX")


def external_actions_blocked() -> bool:
    """True when adapters must refuse every real external action."""
    return dry_run_env() or sandbox_env()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat()


def parse_ts(value: str) -> datetime:
    """Parse an ISO-8601 timestamp (a trailing Z is accepted); naive values are taken as UTC."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timestamp must be a non-empty ISO-8601 string")
    text = value.strip()
    if text[-1] in ("Z", "z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"not an ISO-8601 timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def finite_number(value: Any, name: str) -> float:
    """Return value as a float, refusing bools, non-numbers, NaN and infinities."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"{name} must be a number, got {type(value).__name__}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return number


def to_decimal(value: Any, name: str) -> Decimal:
    """Exact decimal for a finite number (floats go through their shortest repr)."""
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"{name} must be finite, got {value!r}")
        return value
    number = finite_number(value, name)
    try:
        return Decimal(repr(number)) if isinstance(value, float) else Decimal(int(value))
    except InvalidOperation as exc:  # pragma: no cover - finite floats always convert
        raise ValueError(f"{name} is not a usable number: {value!r}") from exc


def to_micro(value: Any, name: str = "amount") -> int:
    """Dollars to integer micro-dollars, rounded half-even."""
    scaled = to_decimal(value, name) * MICRO
    return int(scaled.to_integral_value(rounding=ROUND_HALF_EVEN))


def decimal_to_micro(value: Decimal) -> int:
    return int((value * MICRO).to_integral_value(rounding=ROUND_HALF_EVEN))


def from_micro(micro: int) -> float:
    """Integer micro-dollars to a float number of dollars."""
    return micro / MICRO


def money(value: float) -> str:
    """Format dollars for people: $1,234.56 or -$5.00."""
    sign = "-" if value < 0 else ""
    return f"{sign}${abs(value):,.2f}"


REPLACE_RETRIES = 5  # a PermissionError from Windows (virus scanner, indexer) is retried this many times ...
REPLACE_RETRY_SECONDS = 0.05  # ... this far apart


def replace_with_retry(source: Path, target: Path, retries: int = REPLACE_RETRIES, delay: float = REPLACE_RETRY_SECONDS) -> None:
    """os.replace(source, target), retried up to `retries` more times on PermissionError.

    Windows refuses a replace while another program briefly holds the target open. Any other
    error, or the last PermissionError, is raised for the caller to handle.
    """
    for attempt in range(retries + 1):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt >= retries:
                raise
            time.sleep(delay)


def read_bytes_with_retry(path: Path, retries: int = REPLACE_RETRIES, delay: float = REPLACE_RETRY_SECONDS) -> bytes:
    """Path(path).read_bytes(), retried up to `retries` more times on PermissionError."""
    for attempt in range(retries + 1):
        try:
            return Path(path).read_bytes()
        except PermissionError:
            if attempt >= retries:
                raise
            time.sleep(delay)
    raise PermissionError(str(path))  # pragma: no cover - the loop always returns or raises


def read_text_with_retry(path: Path, retries: int = REPLACE_RETRIES, delay: float = REPLACE_RETRY_SECONDS) -> str:
    """The file as UTF-8 text, retried up to `retries` more times on PermissionError.

    Bytes that are not UTF-8 raise UnicodeDecodeError (a ValueError), never an OSError.
    """
    return read_bytes_with_retry(path, retries, delay).decode("utf-8")


def copy_aside(source: Path, target: Path) -> bool:
    """Best effort: copy a damaged file's bytes to `target` and leave `source` in place. True when copied.

    Callers then replace `source` atomically with a good state, so a failure at any point leaves
    either the damaged file or the good one at `source`, never no file at all.
    """
    try:
        shutil.copyfile(source, target)
        return True
    except OSError:
        return False


def atomic_write_text(path: Path, text: str) -> None:
    """Write text to path through a temporary file and an atomic replace (retried on PermissionError)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    try:
        replace_with_retry(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, payload: Any) -> None:
    atomic_write_text(path, json.dumps(payload, indent=2, sort_keys=True))


def read_json(path: Path, default: Any = None) -> Any:
    """Read a JSON file; a missing, unreadable, non-UTF-8 or non-JSON file gives `default`.

    2.8.0: a read Windows refuses for a moment (the file is just being replaced) is tried again, not taken for "empty".
    """
    try:
        return json.loads(read_bytes_with_retry(path).decode("utf-8"))
    except (OSError, ValueError, RecursionError):  # UnicodeDecodeError is a ValueError
        return default


def load_env_file(home: Path) -> dict[str, str]:
    """Read KEY=VALUE lines from `<home>/.env` (the agent's own folder only, never a parent).

    Returns {} when the file is missing or unreadable. In the test sandbox the file is not
    opened at all. Values are never logged.
    """
    path = Path(home) / ".env"
    if sandbox_env() or not path.is_file():
        return {}
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return {}
    values: dict[str, str] = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, raw = line.partition("=")
        key = key.strip()
        if key.lower().startswith("export "):
            key = key[7:].strip()
        raw = raw.strip()
        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
            raw = raw[1:-1]
        if key:
            values[key] = raw
    return values


def setting(name: str, env_file: Mapping[str, str]) -> str | None:
    """A setting from the process environment, else from the home folder's .env; '' counts as unset."""
    value = os.environ.get(name)
    if value is None or not value.strip():
        value = env_file.get(name)
    if value is None or not str(value).strip():
        return None
    return str(value).strip()
