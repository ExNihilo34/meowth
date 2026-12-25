"""Window tests: a real Qt window drawn off screen, talking over 127.0.0.1 to a made-up Meowth (demo.py)."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if Path("C:/Windows/Fonts").is_dir():  # drawing off screen knows no fonts of its own, and widths need the real ones
    os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")
sys.path.insert(0, str(Path(__file__).parent))
pytest.importorskip("PySide6", reason="the new window needs PySide6; without it Meowth opens the classic one")

import demo as made_up  # noqa: E402

from meowth.desk import app as desk_app  # noqa: E402


@pytest.fixture(scope="session")
def qt():
    return desk_app.make_app()


@pytest.fixture
def pump(qt):
    def run(until=lambda: False, seconds: float = 5.0) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            qt.processEvents()
            if until():
                return True
            time.sleep(0.005)
        return until()

    return run


@pytest.fixture
def opened(qt, tmp_path):
    """opened(**demo options) -> (desk, demo) with one refresh shown."""
    pairs = []

    def make(**options):
        demo = made_up.Demo(tmp_path / f"d{len(pairs)}", **options)
        desk = desk_app.Desk(demo.home, poll=False, fleet_folder=demo.fleet)
        desk.sure = lambda *a, **k: pytest.fail(f"asked unexpectedly: {a[:2]}")
        desk.show()
        desk.render_snapshot(desk.read())
        qt.processEvents()
        pairs.append((desk, demo))
        return desk, demo

    yield make
    for desk, demo in pairs:
        desk.closing.set()
        desk.deleteLater()
        demo.close()
    qt.processEvents()
