from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.core.errors import AppError
from app.modules.ledger.service import ensure_period_open


def test_missing_period_is_opened_in_caller_transaction():
    db = MagicMock()
    db.scalar.return_value = None  # no archive cutover
    period = SimpleNamespace(status="open")
    db.execute.side_effect = [
        MagicMock(scalar_one_or_none=MagicMock(return_value=None)),
        MagicMock(scalar_one_or_none=MagicMock(return_value=42)),
        MagicMock(scalar_one=MagicMock(return_value=period)),
    ]
    with patch("app.modules.ledger.service.write_audit_log") as audit:
        assert ensure_period_open(db, 1, date(2025, 7, 15)) is period
    assert audit.call_args.kwargs["action"] == "period.auto_open"
    db.commit.assert_not_called()


@pytest.mark.parametrize("status", ["closed", "closing_pending"])
def test_closed_or_pending_period_remains_locked(status):
    db = MagicMock()
    db.scalar.return_value = None  # no archive cutover
    db.execute.return_value.scalar_one_or_none.return_value = SimpleNamespace(status=status)
    with pytest.raises(AppError):
        ensure_period_open(db, 1, date(2025, 7, 15))
    assert db.execute.call_count == 1


def test_concurrent_period_creation_does_not_duplicate_audit():
    db = MagicMock()
    db.scalar.return_value = None  # no archive cutover
    period = SimpleNamespace(status="open")
    db.execute.side_effect = [
        MagicMock(scalar_one_or_none=MagicMock(return_value=None)),
        MagicMock(scalar_one_or_none=MagicMock(return_value=None)),
        MagicMock(scalar_one=MagicMock(return_value=period)),
    ]
    with patch("app.modules.ledger.service.write_audit_log") as audit:
        assert ensure_period_open(db, 1, date(2025, 7, 15)) is period
    audit.assert_not_called()

def test_archived_month_cannot_auto_open():
    db = MagicMock()
    db.scalar.return_value = 42
    with pytest.raises(AppError) as exc:
        ensure_period_open(db, 1, date(2026, 9, 30))
    assert exc.value.code == "ARCHIVED_PERIOD"
    db.execute.assert_not_called()
