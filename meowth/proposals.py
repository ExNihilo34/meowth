"""Proposals: the only way Meowth suggests a change to its own rules or limits.

A proposal is a JSON file under <home>/proposals for the owner's approval pipeline. Nothing in
this module (or anywhere in Meowth) edits config.toml, the allow-list, the caps or strategy code.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import math
import re
from pathlib import Path
from typing import Any

from . import __version__
from .config import Config, unreachable_settings
from .ledger import Ledger
from .util import utc_now_iso

log = logging.getLogger(__name__)

MIN_SNAPSHOTS = 120  # about six months of daily snapshots before any judgement
LAG_THRESHOLD = 0.05  # trailing the benchmark by more than five percent of its value
CORE_STEP = 0.25


def write_proposal(
    folder: Path, slug: str, title: str, summary: str, suggested: dict[str, Any], evidence: dict[str, Any]
) -> Path | None:
    """Write one proposal file. Returns its path, or None when a file with that name exists."""
    safe = re.sub(r"[^a-z0-9]+", "-", slug.lower()).strip("-") or "proposal"
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"proposal-{safe}.json"
    payload = {
        "agent": "Meowth",
        "version": __version__,
        "created": utc_now_iso(),
        "status": "proposed",
        "title": title,
        "summary": summary,
        "suggested_config_changes": suggested,
        "evidence": evidence,
        "note": "Meowth cannot apply this itself. If the owner approves, the change is made by "
        "the owner's own release process (a new config or a new release).",
    }
    try:
        with path.open("x", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
    except FileExistsError:
        return None
    log.info("Proposal written: %s", path.name)
    return path


def review_against_benchmark(folder: Path, ledger: Ledger, cfg: Config, month: str) -> Path | None:
    """If Meowth has trailed the same deposits held in the S&P 500 fund, propose a larger index core.

    Needs at least MIN_SNAPSHOTS daily snapshots. At most one proposal per month. Returns the
    proposal path when one was written.
    """
    equity = ledger.series("equity")
    benchmark = ledger.series("benchmark")
    if len(equity) < MIN_SNAPSHOTS or len(benchmark) != len(equity):
        return None
    last_equity, last_benchmark = equity[-1][1], benchmark[-1][1]
    if last_benchmark <= 0:
        return None
    gap = (last_equity - last_benchmark) / last_benchmark
    if gap >= -LAG_THRESHOLD or cfg.core_weight >= 1.0 or cfg.core_symbol not in cfg.allowlist:
        return None
    suggested_weight = min(1.0, round(cfg.core_weight + CORE_STEP, 2))
    evidence = {
        "snapshots": len(equity),
        "equity_usd": last_equity,
        "benchmark_usd": last_benchmark,
        "gap_fraction": gap,
        "first_snapshot": equity[0][0],
        "last_snapshot": equity[-1][0],
    }
    behind = (
        f"Over {len(equity)} daily snapshots Meowth's equity is {abs(gap) * 100:.1f}% below what the same "
        f"deposits would be worth in {cfg.core_symbol}."
    )
    # Never propose a step the current caps would refuse: name the cap that stands in the way instead.
    largest_order = float(cfg.pot_cap_usd) * (suggested_weight + (1.0 - suggested_weight) / cfg.top_n)
    stepped = dataclasses.replace(cfg, core_weight=suggested_weight)
    if len(unreachable_settings(stepped)) > len(unreachable_settings(cfg)) or largest_order > cfg.max_order_usd:
        needed = math.ceil(largest_order)
        return write_proposal(
            folder,
            f"{month}-max-order",
            "Raise the per-order cap before holding more in the S&P 500 fund",
            f"{behind} A larger index core would help, but with max_order_usd at {cfg.max_order_usd:.2f} the buy it "
            f"needs (up to {largest_order:.2f} USD) would be refused. Raising max_order_usd to {needed} would make a "
            f"core_weight of {suggested_weight:.2f} possible; core_weight itself is not changed by this proposal.",
            {"max_order_usd": float(needed)},
            evidence,
        )
    return write_proposal(
        folder,
        f"{month}-core-weight",
        "Hold more of the pot in the S&P 500 fund",
        f"{behind} Raising core_weight from {cfg.core_weight:.2f} to "
        f"{suggested_weight:.2f} would keep that share of the pot in {cfg.core_symbol} for good.",
        {"core_symbol": cfg.core_symbol, "core_weight": suggested_weight},
        evidence,
    )
