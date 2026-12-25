"""2.8.0: a file Windows refuses to open for a moment is not an empty file."""
import json
from pathlib import Path

import pytest

from meowth import adopted, login_watch, util
from meowth.mcp_client import _FileTokenStorage


@pytest.fixture
def refuse(monkeypatch):
    """refuse(path, times): the next `times` reads of `path` are refused, as while a virus scanner holds it."""
    left = {}
    real = Path.read_bytes

    def read_bytes(self):
        if left.get(self, 0) > 0:
            left[self] -= 1
            raise PermissionError(13, "in use")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    monkeypatch.setattr(util.time, "sleep", lambda seconds: None)
    return left.__setitem__


@pytest.mark.parametrize("times", [1, 999])
def test_new_sign_in_keeps_the_registration_next_to_it(tmp_path, refuse, times):
    path = tmp_path / "mcp_auth.json"
    path.write_text(json.dumps({"client_info": {"client_id": "made-up"}, "tokens": {"a": 1}}), encoding="utf-8")
    store = _FileTokenStorage(path)
    assert store._read()["client_info"]
    refuse(path, times)
    store._write("tokens", {"a": 2})
    refuse(path, 0)
    assert json.loads(path.read_text(encoding="utf-8")) == {"client_info": {"client_id": "made-up"}, "tokens": {"a": 2}}


def test_a_removed_or_damaged_sign_in_is_not_brought_back_from_memory(tmp_path):
    path = tmp_path / "mcp_auth.json"
    store = _FileTokenStorage(path)
    store._write("tokens", {"a": 1})
    path.write_text("{broken", encoding="utf-8")
    assert store._read() == {}
    path.unlink()
    assert store._read() == {}


def test_adopted_symbols_are_never_replaced_by_an_empty_record(tmp_path, refuse):
    adopted.record_adopted(tmp_path, "NIO", 50, 2.39, "2026-12-06T00:00:00+00:00")
    file = adopted.path(tmp_path)
    before = file.read_text(encoding="utf-8")
    refuse(file, 1)
    adopted.record_adopted(tmp_path, "XYZ", 1, 5.0, "2026-12-07T00:00:00+00:00")
    assert adopted.symbols(tmp_path) == ("NIO", "XYZ") and before != file.read_text(encoding="utf-8")
    before = file.read_text(encoding="utf-8")
    refuse(file, 999)
    with pytest.raises(OSError):  # the engine logs this one and carries on
        adopted.record_adopted(tmp_path, "ABC", 1, 5.0, "2026-12-08T00:00:00+00:00")
    assert adopted.note_pending(tmp_path, "ABC", "2026-12-08T00:00:00+00:00") == "2026-12-08T00:00:00+00:00"
    adopted.clear_pending(tmp_path, "ABC")
    refuse(file, 0)
    assert file.read_text(encoding="utf-8") == before


def test_small_files_are_read_again_before_they_count_as_empty(tmp_path, refuse):
    path = tmp_path / "x.json"
    path.write_text('{"a": 1}', encoding="utf-8")
    refuse(path, 2)
    assert util.read_json(path) == {"a": 1}
    auth = tmp_path / login_watch.AUTH_FILE
    auth.write_text('{"tokens": {"expires_in": 3600}}', encoding="utf-8")
    refuse(auth, 2)
    assert login_watch.login_expiry(tmp_path) is not None
