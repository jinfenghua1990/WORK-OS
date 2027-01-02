"""Unit tests for pending approval cancellation (requester/owner self-withdraw)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.core.errors import AppError
from app.modules.ledger import service as ledger_service


def _actor(user_id: int, username: str, roles: tuple[str, ...]) -> SimpleNamespace:
    return SimpleNamespace(id=user_id, username=username, roles=roles, ip_address="127.0.0.1")


def _fake_db(req_obj: object, period_obj: object | None = None) -> MagicMock:
    db = MagicMock()
    results = [req_obj]
    if period_obj is not None:
        results.append(period_obj)

    def _execute(_stmt):
        res = MagicMock()
        res.scalar_one_or_none.return_value = results.pop(0) if results else None
        return res

    db.execute.side_effect = _execute
    return db


def test_cancel_request_allows_requester_and_reopens_closing_period(monkeypatch: pytest.MonkeyPatch) -> None:
    req = SimpleNamespace(
        id=10,
        status="pending",
        requested_by=7,
        approval_type="period_close",
        target_id="42",
        approved_by=None,
        approved_at=None,
        decision_note=None,
    )
    period = SimpleNamespace(id=42, status="closing_pending")
    db = _fake_db(req, period)
    audit_calls: list[dict[str, object]] = []
    monkeypatch.setattr(ledger_service, "write_audit_log", lambda _db, **kw: audit_calls.append(kw))

    out = ledger_service.cancel_request(db, 10, "填写有误撤回", _actor(7, "clerk1", ("finance_clerk",)))

    assert out is req
    assert req.status == "cancelled"
    assert req.approved_by is None
    assert req.decision_note == "填写有误撤回"
    assert period.status == "open"
    assert audit_calls and audit_calls[0]["action"] == "approval.cancel"
    db.commit.assert_called_once()


def test_cancel_request_runs_registered_reject_handler_for_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    req = SimpleNamespace(
        id=11,
        status="pending",
        requested_by=9,
        approval_type="test_custom_approval",
        target_id="99",
        approved_by=None,
        approved_at=None,
        decision_note=None,
    )
    db = _fake_db(req)
    rolled_back: list[int] = []
    monkeypatch.setitem(
        ledger_service._APPROVAL_REJECT_HANDLERS,
        "test_custom_approval",
        lambda _db, r, _actor: rolled_back.append(r.id),
    )
    monkeypatch.setattr(ledger_service, "write_audit_log", lambda _db, **kw: None)

    out = ledger_service.cancel_request(db, 11, "", _actor(1, "boss", ("owner",)))

    assert out.status == "cancelled"
    assert out.approved_by is None
    assert out.decision_note == "提交人自行撤回"
    assert rolled_back == [11]


def test_cancel_request_blocks_unrelated_non_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    req = SimpleNamespace(
        id=12,
        status="pending",
        requested_by=9,
        approval_type="manual_journal",
        target_id="50",
    )
    db = _fake_db(req)
    monkeypatch.setattr(ledger_service, "write_audit_log", lambda _db, **kw: None)

    with pytest.raises(AppError) as exc_info:
        ledger_service.cancel_request(db, 12, "越权撤回", _actor(8, "other", ("finance_clerk",)))

    assert exc_info.value.code == "CANCEL_FORBIDDEN"
    assert exc_info.value.status_code == 403


def test_cancel_request_rejects_already_decided(monkeypatch: pytest.MonkeyPatch) -> None:
    req = SimpleNamespace(
        id=13,
        status="approved",
        requested_by=7,
        approval_type="manual_journal",
        target_id="51",
    )
    db = _fake_db(req)
    monkeypatch.setattr(ledger_service, "write_audit_log", lambda _db, **kw: None)

    with pytest.raises(AppError) as exc_info:
        ledger_service.cancel_request(db, 13, "", _actor(7, "clerk1", ("finance_clerk",)))

    assert exc_info.value.code == "APPROVAL_ALREADY_DECIDED"
    assert exc_info.value.status_code == 409
