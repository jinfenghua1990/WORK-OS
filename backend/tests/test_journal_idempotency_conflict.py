"""Conflict handling in create_journal_entry must not discard caller writes."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.errors import AppError
from app.modules.ledger import service as ledger_service
from app.modules.ledger.schemas import JournalEntryCreateRequest, JournalLineIn


class _Nested:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _payload():
    return JournalEntryCreateRequest(
        entity_id=1,
        entry_date=date(2026, 12, 1),
        entry_type="auto",
        description="冲突测试凭证",
        source_type="test",
        idempotency_key="conflict-key",
        lines=[
            JournalLineIn(account_id=1, orig_debit=Decimal("10"), orig_credit=Decimal("0")),
            JournalLineIn(account_id=2, orig_debit=Decimal("0"), orig_credit=Decimal("10")),
        ],
    )


@pytest.fixture()
def ledger(monkeypatch):
    monkeypatch.setattr(ledger_service, "_get_entity_and_base_minor",
                        lambda db, entity_id: (SimpleNamespace(id=entity_id, name="主体"), 2))
    monkeypatch.setattr(ledger_service, "ensure_period_open", lambda *a, **k: None)
    monkeypatch.setattr(ledger_service, "write_audit_log", lambda *a, **k: None)
    monkeypatch.setattr(ledger_service, "_build_journal_lines_models",
                        lambda db, *, entity, base_minor, lines_in, enforce_postable: ([], Decimal("10"), Decimal("10")))
    db = MagicMock()
    db.begin_nested.return_value = _Nested()
    return db


def _found(value):
    return MagicMock(scalar_one_or_none=MagicMock(return_value=value))


def test_flush_conflict_uses_a_savepoint_and_keeps_caller_writes(ledger):
    # First lookup finds nothing; the post-conflict lookup finds the winner.
    ledger.execute.side_effect = [_found(None), _found(SimpleNamespace(id=99, entry_no="JE-1"))]
    ledger.flush.side_effect = IntegrityError("INSERT", {}, Exception("duplicate key"))
    with pytest.raises(AppError) as exc:
        ledger_service.create_journal_entry(
            ledger, _payload(), SimpleNamespace(id=7, username="tester", ip_address=None), commit=False)
    assert exc.value.status_code == 409
    # A full session rollback here would discard the stock, FIFO and draft rows
    # this commit=False caller already wrote in the same transaction.
    ledger.rollback.assert_not_called()
    ledger.begin_nested.assert_called_once()


def test_standalone_call_returns_the_winner_on_conflict(ledger):
    winner = SimpleNamespace(id=99, entry_no="JE-1")
    ledger.execute.side_effect = [_found(None), _found(winner)]
    ledger.flush.side_effect = IntegrityError("INSERT", {}, Exception("duplicate key"))
    entry = ledger_service.create_journal_entry(
        ledger, _payload(), SimpleNamespace(id=7, username="tester", ip_address=None), commit=True)
    assert entry is winner
    ledger.begin_nested.assert_called_once()


def test_existing_key_is_refused_for_a_nested_caller(ledger):
    ledger.execute.return_value.scalar_one_or_none.return_value = SimpleNamespace(id=99, entry_no="JE-1")
    with pytest.raises(AppError) as exc:
        ledger_service.create_journal_entry(
            ledger, _payload(), SimpleNamespace(id=7, username="tester", ip_address=None), commit=False)
    assert exc.value.status_code == 409
    ledger.add.assert_not_called()


def test_existing_key_is_idempotent_for_a_standalone_call(ledger):
    winner = SimpleNamespace(id=99, entry_no="JE-1")
    ledger.execute.return_value.scalar_one_or_none.return_value = winner
    entry = ledger_service.create_journal_entry(
        ledger, _payload(), SimpleNamespace(id=7, username="tester", ip_address=None), commit=True)
    assert entry is winner
    ledger.add.assert_not_called()


def test_idempotency_key_never_resolves_across_entities(ledger, monkeypatch):
    captured = {}

    def fake_execute(stmt, *a, **k):
        captured["sql"] = str(stmt)
        return MagicMock(scalar_one_or_none=MagicMock(return_value=None))

    ledger.execute.side_effect = fake_execute
    ledger.flush.side_effect = IntegrityError("INSERT", {}, Exception("duplicate key"))
    with pytest.raises(AppError):
        ledger_service.create_journal_entry(
            ledger, _payload(), SimpleNamespace(id=7, username="tester", ip_address=None), commit=False)
    assert "entity_id" in captured["sql"]
