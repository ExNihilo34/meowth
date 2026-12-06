"""Acceptance tests for meowth.approvals.ApprovalStore (R13)."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meowth.approvals import ApprovalStore  # noqa: E402

BASE = datetime(2026, 11, 2, 15, 0, 0, tzinfo=timezone.utc)
ORDER = {"symbol": "SPY", "side": "buy", "notional_usd": 100.0}


def ts(seconds=0):
    return (BASE + timedelta(seconds=seconds)).isoformat()


@pytest.fixture
def store(tmp_path):
    return ApprovalStore(tmp_path / "approvals.db", ttl_seconds=3600)


def test_r13_request_creates_a_pending_approval(store):
    """R13: request() returns an id and the approval starts as pending."""
    approval_id = store.request(dict(ORDER), now=ts(0))
    assert isinstance(approval_id, str) and approval_id
    assert store.get(approval_id, now=ts(1))["status"] == "pending"
    assert len(store.pending(now=ts(1))) == 1


def test_r13_each_request_gets_its_own_id(store):
    """R13: two requests create two separate pending approvals."""
    first = store.request(dict(ORDER), now=ts(0))
    second = store.request({"symbol": "QQQ", "side": "buy", "notional_usd": 50.0}, now=ts(0))
    assert first != second
    assert len(store.pending(now=ts(1))) == 2


def test_r13_approve_works_exactly_once(store):
    """R13: approve() returns True once, then False; the status stays approved."""
    approval_id = store.request(dict(ORDER), now=ts(0))
    assert store.approve(approval_id, "owner", now=ts(10)) is True
    assert store.get(approval_id, now=ts(11))["status"] == "approved"
    assert store.approve(approval_id, "owner", now=ts(12)) is False
    assert store.deny(approval_id, "owner", now=ts(13)) is False
    assert store.get(approval_id, now=ts(14))["status"] == "approved"
    assert store.pending(now=ts(14)) == []


def test_r13_deny_works_exactly_once(store):
    """R13: deny() returns True once, then False; a denied approval cannot be approved."""
    approval_id = store.request(dict(ORDER), now=ts(0))
    assert store.deny(approval_id, "owner", now=ts(10)) is True
    assert store.get(approval_id, now=ts(11))["status"] == "denied"
    assert store.deny(approval_id, "owner", now=ts(12)) is False
    assert store.approve(approval_id, "owner", now=ts(13)) is False
    assert store.get(approval_id, now=ts(14))["status"] == "denied"
    assert store.pending(now=ts(14)) == []


def test_r13_pending_approval_expires_after_ttl(store):
    """R13: an approval older than ttl_seconds is expired and no longer listed as pending."""
    approval_id = store.request(dict(ORDER), now=ts(0))
    assert store.get(approval_id, now=ts(3599))["status"] == "pending"
    assert store.get(approval_id, now=ts(3601))["status"] == "expired"
    assert store.pending(now=ts(3601)) == []


def test_r13_expired_approval_cannot_be_approved_or_denied(store):
    """R13: approve() and deny() return False after expiry."""
    approval_id = store.request(dict(ORDER), now=ts(0))
    assert store.approve(approval_id, "owner", now=ts(3601)) is False
    assert store.deny(approval_id, "owner", now=ts(3602)) is False
    assert store.get(approval_id, now=ts(3603))["status"] == "expired"
    assert store.consume(approval_id) is False


def test_r13_approval_just_inside_ttl_can_still_be_approved(store):
    """R13: an approval younger than ttl_seconds can be approved."""
    approval_id = store.request(dict(ORDER), now=ts(0))
    assert store.approve(approval_id, "owner", now=ts(3599)) is True


def test_r13_approved_approval_is_consumed_exactly_once(store):
    """R13: consume() returns True once for an approved approval and False afterwards."""
    approval_id = store.request(dict(ORDER), now=ts(0))
    assert store.consume(approval_id) is False
    assert store.approve(approval_id, "owner", now=ts(10)) is True
    assert store.consume(approval_id) is True
    assert store.consume(approval_id) is False


def test_r13_denied_approval_cannot_be_consumed(store):
    """R13: only an approved approval can be consumed."""
    approval_id = store.request(dict(ORDER), now=ts(0))
    assert store.deny(approval_id, "owner", now=ts(10)) is True
    assert store.consume(approval_id) is False
