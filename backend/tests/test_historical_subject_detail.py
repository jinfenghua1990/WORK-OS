"""Historical detail is read-only, entity-scoped, and preserves signed entries."""
from datetime import date
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.main import create_app
from app.modules.evidence.models import EvidenceFile
from app.modules.foundation.deps import CurrentUser, get_current_user
from app.modules.foundation.models import Entity, User
from app.modules.ledger.historical import HistoricalVoucher


def test_historical_subject_detail_is_scoped_and_preserves_red_entries():
    settings = get_settings()
    url = make_url(settings.test_database_url or settings.database_url)
    if (url.host, url.port or 5432, url.database) not in {
        ("127.0.0.1", 5432, "workos_v2_test"), ("127.0.0.1", 5439, "workos_v2_test")
    }:
        pytest.skip("requires an isolated test database")
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                with Session(bind=connection, join_transaction_mode="create_savepoint") as db:
                    token = uuid4().hex
                    user = User(username="u" + token[:16], display_name="test", password_hash="test-only")
                    entity = Entity(code="A" + token[:16], name="test A " + token, taxpayer_type="general", base_currency="CNY")
                    other = Entity(code="B" + token[:16], name="test B " + token, taxpayer_type="general", base_currency="CNY")
                    db.add_all([user, entity, other]); db.flush()
                    evidence = EvidenceFile(entity_id=entity.id, sha256=token * 2, storage_backend="r2",
                        object_key=token, original_filename="voucher.json", byte_size=1, uploaded_by=user.id)
                    db.add(evidence); db.flush()
                    for idx, (subject_entity, period, debit) in enumerate([
                        (entity, "2026-01", "-10.00"), (entity, "2026-02", "20.00"), (other, "2026-01", "99.00")
                    ]):
                        db.add(HistoricalVoucher(entity_id=subject_entity.id, source_key=f"{token}:{idx}",
                            period_ym=period, voucher_date=date(2026, int(period[-2:]), 1), voucher_no=f"记-{idx}",
                            debit=0, credit=0, lines=[{"subject_code":"1001", "subject_name":"银行存款",
                            "memo":"测试", "debit":debit, "credit":"0"}], source_header={},
                            content_hash=token * 2, evidence_file_id=evidence.id, created_by=user.id))
                    db.flush()
                    actor = CurrentUser(id=user.id, username=user.username, display_name=user.display_name,
                        email=None, roles=frozenset({"viewer"}), ip_address=None)
                    app = create_app(settings)
                    app.dependency_overrides[get_db] = lambda: db
                    app.dependency_overrides[get_current_user] = lambda: actor
                    with TestClient(app) as client:
                        base = "/api/v1/ledger/historical/subject-detail"
                        params = {"entity_id": entity.id, "subject_code": "1001", "period": "2026-01"}
                        result = client.get(base, params=params)
                        assert result.status_code == 200, result.text
                        assert result.json()["total"] == 1
                        assert result.json()["rows"][0]["debit"] == "-10.00"
                        params.pop("period")
                        params.update({"offset": 1, "limit": 1})
                        result = client.get(base, params=params).json()
                        assert result["total"] == 2 and result["rows"][0]["period"] == "2026-01"
                        assert client.get(base, params={**params, "period":"2026-99"}).status_code == 422
            finally:
                transaction.rollback()
    finally:
        engine.dispose()
