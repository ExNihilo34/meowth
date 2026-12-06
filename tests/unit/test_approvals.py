import pytest

from meowth.approvals import ApprovalStore

T0 = "2026-03-02T15:00:00+00:00"
ORDER = {"symbol": "SPY", "side": "buy", "notional_usd": 100.0}


def test_approve_once_then_consume_once(approvals):
    approval_id = approvals.request(ORDER, now=T0)
    assert approvals.get(approval_id, now=T0)["status"] == "pending"
    assert [item["id"] for item in approvals.pending(now=T0)] == [approval_id]
    assert approvals.consume(approval_id) is False  # not approved yet
    assert approvals.approve(approval_id, by="owner", now="2026-03-02T16:00:00+00:00") is True
    assert approvals.approve(approval_id, by="owner", now="2026-03-02T16:00:01+00:00") is False
    assert approvals.deny(approval_id, by="owner", now="2026-03-02T16:00:02+00:00") is False
    got = approvals.get(approval_id, now=T0)
    assert got["status"] == "approved" and got["order"] == ORDER and got["decided_by"] == "owner"
    assert approvals.pending(now=T0) == []
    assert approvals.consume(approval_id) is True
    assert approvals.consume(approval_id) is False


def test_deny_once(approvals):
    approval_id = approvals.request(ORDER, now=T0)
    assert approvals.deny(approval_id, by="owner", now=T0) is True
    assert approvals.approve(approval_id, by="owner", now=T0) is False
    assert approvals.get(approval_id, now=T0)["status"] == "denied"
    assert approvals.consume(approval_id) is False


def test_expiry(approvals):
    approval_id = approvals.request(ORDER, now=T0)
    assert approvals.get(approval_id, now="2026-03-03T15:00:00+00:00")["status"] == "pending"  # exactly ttl old
    late = "2026-03-03T15:00:01+00:00"
    assert approvals.get(approval_id, now=late)["status"] == "expired"
    assert approvals.pending(now=late) == []
    assert approvals.approve(approval_id, by="owner", now=late) is False
    assert approvals.deny(approval_id, by="owner", now=late) is False
    assert approvals.consume(approval_id) is False


def test_custom_ttl_zero_and_validation(tmp_path):
    store = ApprovalStore(tmp_path / "a.db", ttl_seconds=0)
    approval_id = store.request(ORDER, now=T0)
    assert store.approve(approval_id, by="owner", now="2026-03-02T15:00:01+00:00") is False
    store.close()
    for bad in (-1, float("nan"), float("inf"), "60", True):
        with pytest.raises(ValueError):
            ApprovalStore(tmp_path / "b.db", ttl_seconds=bad)


def test_unknown_ids_and_bad_input(approvals):
    assert approvals.approve("nope", by="owner") is False
    assert approvals.consume("nope") is False
    with pytest.raises(KeyError):
        approvals.get("nope")
    with pytest.raises(ValueError):
        approvals.request("not a dict")
    with pytest.raises(ValueError):
        approvals.request({"notional_usd": float("nan")})
    approval_id = approvals.request(ORDER)
    with pytest.raises(ValueError):
        approvals.approve(approval_id, by="")


def test_persists_across_reopen(tmp_path):
    first = ApprovalStore(tmp_path / "a.db")
    approval_id = first.request(ORDER)
    first.approve(approval_id, by="owner")
    first.close()
    second = ApprovalStore(tmp_path / "a.db")
    assert second.get(approval_id)["status"] == "approved"
    assert second.consume(approval_id) is True
    second.close()
