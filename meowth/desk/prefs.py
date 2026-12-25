"""What the window remembers between openings. A damaged or missing file simply means the defaults."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from ..util import atomic_write_json, read_json
from . import visit

log = logging.getLogger(__name__)

FILE_NAME = "window.json"
TEXT_SIZES = (90, 100, 115, 130, 150)  # percent
DEFAULTS: dict[str, Any] = {
    "page": "Overview", "text_size": 100, "geometry": "", "chart_range": "All", "holdings_sort": [4, 1], "looked": None,
}


def _clean(raw: Any) -> dict[str, Any]:
    out = {key: (list(value) if isinstance(value, list) else value) for key, value in DEFAULTS.items()}
    if not isinstance(raw, dict):
        return out
    for key in ("page", "geometry", "chart_range"):
        if isinstance(raw.get(key), str) and len(raw[key]) < 4000:
            out[key] = raw[key]
    if raw.get("text_size") in TEXT_SIZES and not isinstance(raw["text_size"], bool):
        out["text_size"] = raw["text_size"]
    sort = raw.get("holdings_sort")
    if (isinstance(sort, list) and len(sort) == 2 and all(type(n) is int for n in sort)
            and 0 <= sort[0] <= 20 and sort[1] in (0, 1)):
        out["holdings_sort"] = sort
    out["looked"] = visit.readable(raw.get("looked"))
    return out


def load(home: Path) -> dict[str, Any]:
    try:
        return _clean(read_json(Path(home) / "data" / FILE_NAME))
    except Exception:  # noqa: BLE001 - a memory file must never keep the window from opening
        return _clean(None)


def save(home: Path, prefs: dict[str, Any]) -> bool:
    """Write the file whole or not at all. False when it could not be written (the window carries on)."""
    folder = Path(home) / "data"
    if not folder.is_dir():
        return False  # never create a home folder's parts from here
    try:
        atomic_write_json(folder / FILE_NAME, _clean(prefs))
        return True
    except OSError as exc:
        log.warning("The window's size and page could not be remembered: %s", exc)
        return False
