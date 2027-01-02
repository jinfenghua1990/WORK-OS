"""Unit tests for solo-owner mode (owner self-approval, self-rejection, direct posting)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.core.errors import AppError
from app.modules.ledger import service as ledger_service


def _actor(user_id: int, username: str, roles: tuple[str, ...]) -> SimpleNamespace:
    return SimpleNamespace(id=user_id, username=username, roles=roles, ip_address="127.0.0.1")


def _fake_db(*objects: object) -> MagicMock:
    db = MagicMock()
    results = list(objects)

    def _execute(_stmt):
        res = MagicMock()
        res.scalar_one_or_none.return_value = results.pop(0) if results else None
        return res

    db.execute.side_effect = _execute
    return db


def _mock_settings(monkeypatch: pytest.MonkeyPatch, enabled: bool) -> None:
    monkeypatch.setattr(
        ledger_service,
        "get_settings",
        lambda: SimpleNamespace(owner_self_approval_enabled=enabled),
    )


def test_owner_can_self_approve_in_solo_mode_without_violating_db_check(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_settings(monkeypatch, True)
    req = SimpleNamespace(
        id=21,
        status="pending",
        requested_by=1,
        approval_type="manual_journal",
        target_type="journal_entry",
        target_id="101",
        approved_by=None,
        approved_at=None,
        decision_note=None,
    )
    entry = SimpleNamespace(id=101, created_by=1, status="draft")
    db = _fake_db(req, entry)
    posted: list[int] = []
    audits: list[dict[str, object]] = []
    monkeypatch.setattr(ledger_service, "_post_journal_entry_internal", lambda _db, e, _actor: posted.append(e.id))
    monkeypatch.setattr(ledger_service, "write_audit_log", lambda _db, **kw: audits.append(kw))

    out = ledger_service.approve_request(db, 21, "", _actor(1, "jinfenghua", ("owner",)))

    assert out.status == "approved"
    # approved_by remains NULL on self-approval so ck_approval_requests_no_self_approval holds.
    assert out.approved_by is None
    assert out.approved_at is not None
    assert out.decision_note == "老板单人确认通过"
    assert posted == [101]
    assert audits and audits[0]["after_snapshot"]["self_approved"] is True
    db.commit.assert_called_once()


def test_non_owner_cannot_self_approve_even_when_solo_mode_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_settings(monkeypatch, True)
    req = SimpleNamespace(
        id=22,
        status="pending",
        requested_by=5,
        approval_type="manual_journal",
        target_type="journal_entry",
        target_id="102",
    )
    db = _fake_db(req)

    with pytest.raises(AppError) as exc_info:
        ledger_service.approve_request(db, 22, "尝试自审", _actor(5, "approver1", ("finance_approver",)))

    assert exc_info.value.code == "SELF_APPROVAL_FORBIDDEN"
    assert exc_info.value.status_code == 403


def test_owner_cannot_self_approve_when_solo_mode_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_settings(monkeypatch, False)
    req = SimpleNamespace(
        id=23,
        status="pending",
        requested_by=1,
        approval_type="manual_journal",
        target_type="journal_entry",
        target_id="103",
    )
    db = _fake_db(req)

    with pytest.raises(AppError) as exc_info:
        ledger_service.approve_request(db, 23, "自审", _actor(1, "jinfenghua", ("owner",)))

    assert exc_info.value.code == "SELF_APPROVAL_FORBIDDEN"
    assert exc_info.value.status_code == 403


def test_owner_can_self_reject_in_solo_mode_and_reopen_period(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_settings(monkeypatch, True)
    req = SimpleNamespace(
        id=24,
        status="pending",
        requested_by=1,
        approval_type="period_close",
        target_type="accounting_period",
        target_id="9",
        approved_by=None,
        approved_at=None,
        decision_note=None,
    )
    period = SimpleNamespace(id=9, status="closing_pending")
    db = _fake_db(req, period)
    audits: list[dict[str, object]] = []
    monkeypatch.setattr(ledger_service, "write_audit_log", lambda _db, **kw: audits.append(kw))

    out = ledger_service.reject_request(db, 24, "", _actor(1, "jinfenghua", ("owner",)))

    assert out.status == "rejected"
    assert out.approved_by is None
    assert out.decision_note == "老板单人驳回"
    assert period.status == "open"
    assert audits and audits[0]["after_snapshot"]["self_rejected"] is True


def test_owner_can_post_manual_journal_directly_in_solo_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_settings(monkeypatch, True)
    entry = SimpleNamespace(id=200, entry_type="manual", source_type=None, status="draft")
    db = _fake_db(entry)
    posted: list[int] = []
    monkeypatch.setattr(ledger_service, "_post_journal_entry_internal", lambda _db, e, _actor: posted.append(e.id))

    out = ledger_service.post_journal_entry_direct(db, 200, _actor(1, "jinfenghua", ("owner",)))

    assert out is entry
    assert posted == [200]
    db.commit.assert_called_once()


def test_manual_journal_direct_post_blocked_when_solo_mode_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_settings(monkeypatch, False)
    entry = SimpleNamespace(id=201, entry_type="manual", source_type=None, status="draft")
    db = _fake_db(entry)

    with pytest.raises(AppError) as exc_info:
        ledger_service.post_journal_entry_direct(db, 201, _actor(1, "jinfenghua", ("owner",)))

    assert exc_info.value.code == "DUAL_APPROVAL_REQUIRED"
    assert exc_info.value.status_code == 409
