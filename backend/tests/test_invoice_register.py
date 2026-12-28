"""Stage 3A API contract tests; no live DB or business data is used."""
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql

from app.main import create_app  # Load application modules in the same order as production.
from app.core.database import get_db
from app.core.errors import register_exception_handlers
from app.modules.foundation.deps import CurrentUser, get_current_user
from app.modules.treasury.router import router

def client_for(roles, database):
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: database
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        id=1, username="test", display_name="Test", email=None,
        roles=frozenset(roles), ip_address=None,
    )
    return TestClient(app)

def mock_result(*, count=None, rows=None, one=None):
    result = Mock()
    result.scalar_one.return_value = count
    result.one.return_value = one
    result.all.return_value = rows or []
    scalar_result = MagicMock()
    scalar_result.all.return_value = rows or []
    scalar_result.__iter__.return_value = iter(rows or [])
    result.scalars.return_value = scalar_result
    return result

@pytest.mark.parametrize("direction", ["input", "output"])
def test_register_direction_scope_and_page(direction, monkeypatch):
    db = Mock()
    db.scalars.return_value.all.return_value = []
    from app.modules.treasury import service
    from app.modules.ledger import monthly_bookkeeper
    monkeypatch.setattr(service, "_get_account_maps", lambda db: ({}, {}))
    monkeypatch.setattr(monthly_bookkeeper, "has_invoice_account_column", lambda db: False)
    db.execute.side_effect = [
        mock_result(one=(20, 11)),
        mock_result(rows=[]),
    ]
    with client_for(["finance_clerk"], db) as c:
        res = c.get(f"/api/v1/treasury/invoice-register/{direction}", params={
            "entity_id": 4, "year": 2026, "assignment":"unassigned",
            "page": 2, "page_size": 5, "search":"供应商",
        })
    assert res.status_code == 200, res.text
    assert res.json() == {"items":[], "total":9, "scope_total":20, "unassigned":9, "page":2, "page_size":5}
    queries = [call.args[0] for call in db.execute.call_args_list]
    for q in queries:
        compiled = q.compile(dialect=postgresql.dialect())
        sql = str(compiled)
        assert "invoices.direction" in sql and direction in compiled.params.values()
        assert "invoices.entity_id" in sql and 4 in compiled.params.values()
        assert "invoices.period_ym LIKE" in sql and "2026-%" in compiled.params.values()
        assert "invoices.counterparty_name" in sql
    assert "EXISTS" in str(queries[-1])
    assert "LIMIT" in str(queries[-1]) and "OFFSET" in str(queries[-1])

def test_ops_cannot_read_group_invoice_register_or_old_list():
    db=Mock()
    with client_for(["ops_clerk"],db) as c:
        for path in ("invoice-register/input","invoice-register/output","invoices/input","invoices/output"):
            assert c.get("/api/v1/treasury/"+path).status_code==403
    db.execute.assert_not_called()

def test_invalid_direction_and_assignment_rejected():
    db=Mock()
    with client_for(["owner"],db) as c:
        assert c.get("/api/v1/treasury/invoice-register/other").status_code==422
        assert c.get("/api/v1/treasury/invoice-register/input?assignment=confirmed").status_code==422
    db.execute.assert_not_called()

@pytest.mark.parametrize("existing_entity,category,expected", [
    (8, "import_invoice_input", "EVIDENCE_ENTITY_CONFLICT"),
    (None, "import_invoice_input", "EVIDENCE_ENTITY_CONFLICT"),
    (4, "import_invoice_output", "EVIDENCE_DIRECTION_CONFLICT"),
])
def test_invoice_upload_rejects_conflicting_archive(existing_entity, category, expected):
    from types import SimpleNamespace
    from app.core.errors import AppError
    from app.modules.evidence.service import create_import_batch_from_upload
    db=Mock()
    storage=Mock()
    db.get.return_value=SimpleNamespace(is_active=True)
    db.execute.return_value.scalar_one_or_none.return_value=SimpleNamespace(
        entity_id=existing_entity, file_category=category,
    )
    actor=CurrentUser(1,"test","Test",None,frozenset({"finance_clerk"}),None)
    with pytest.raises(AppError) as exc:
        create_import_batch_from_upload(db,storage,data=b"number,amount\n123,100\n",filename="invoice.csv",
                                        content_type="text/csv",batch_type="invoice_input",entity_id=4,
                                        actor=actor,auto_process=False)
    assert exc.value.code==expected
    storage.put_bytes.assert_not_called()

def test_archived_invoice_rejects_cross_direction_processing():
    from types import SimpleNamespace
    from app.core.errors import AppError
    from app.modules.evidence.service import process_archived_evidence_file
    actor=CurrentUser(1,"test","Test",None,frozenset({"finance_clerk"}),None)
    db,storage=Mock(),Mock()
    with pytest.raises(AppError) as exc:
        process_archived_evidence_file(db,storage,
            evidence_file=SimpleNamespace(file_category="import_invoice_input"),
            batch_type="invoice_output",actor=actor)
    assert exc.value.code=="EVIDENCE_DIRECTION_CONFLICT"
    db.execute.assert_not_called()
