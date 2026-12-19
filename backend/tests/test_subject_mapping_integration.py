"""Integration test using a disposable PostgreSQL database and rolled-back data."""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.main import create_app
from app.modules.foundation.deps import CurrentUser, get_current_user
from app.modules.foundation.models import Entity, User
from app.modules.ledger.models import Account
from app.modules.tax_integration import lemon_read
from app.modules.tax_integration.models import TaxSubjectMapping


def test_subject_mapping_is_confirmed_audited_and_scoped(monkeypatch):
    settings=get_settings()
    url=make_url(settings.test_database_url or settings.database_url)
    if (url.host,url.port or 5432,url.database) not in {
        ("127.0.0.1",5432,"workos_v2_test"),("127.0.0.1",5439,"workos_v2_test")
    }:
        pytest.skip("requires an isolated test database")
    engine=create_engine(url)
    try:
        with engine.connect() as connection:
            transaction=connection.begin()
            try:
                with Session(bind=connection,join_transaction_mode="create_savepoint") as db:
                    token=uuid4().hex[:16]
                    user=User(username="u"+token,display_name="test",password_hash="test-only")
                    entity=Entity(code="E"+token,name="test"+token,taxpayer_type="general",base_currency="CNY")
                    account=Account(code="T"+token,name="test account",category="asset",normal_side="debit")
                    db.add_all([user,entity,account])
                    db.flush()
                    actor=CurrentUser(id=user.id,username=user.username,display_name=user.display_name,
                                      email=None,roles=frozenset({"owner"}),ip_address=None)
                    monkeypatch.setattr(lemon_read,"read_subjects",lambda entity:[
                        {"code":"1001","name":"cash","category":"asset","side":"debit","leaf":"1"}])
                    monkeypatch.setattr(lemon_read,"book_fingerprint",lambda:"a"*64)
                    app=create_app(settings)
                    app.dependency_overrides[get_db]=lambda:db
                    app.dependency_overrides[get_current_user]=lambda:actor
                    with TestClient(app) as client:
                        base="/api/v1/tax-integration/cloud-finance"
                        payload={"entity_id":entity.id,"cloud_code":"1001","cloud_name":"cash",
                                 "account_id":account.id,"account_code":account.code,"account_name":account.name,
                                 "account_side":account.normal_side,"account_category":account.category,"confirmed":False}
                        assert client.post(base+"/subject-mapping",json=payload).status_code==422
                        payload["confirmed"]=True
                        response=client.post(base+"/subject-mapping",json=payload)
                        assert response.status_code==200, response.text
                        rows=client.get(base+"/subject-mapping-preview",params={"entity_id":entity.id})
                        assert rows.status_code==200, rows.text
                        assert rows.json()["subjects"][0]["mapped"]["id"]==account.id
                        assert db.scalar(select(TaxSubjectMapping.id).where(
                            TaxSubjectMapping.entity_id==entity.id,TaxSubjectMapping.cloud_code=="1001"))
                        payload["cloud_name"]="outdated"
                        assert client.post(base+"/subject-mapping",json=payload).status_code==409
            finally:
                transaction.rollback()
    finally:
        engine.dispose()
