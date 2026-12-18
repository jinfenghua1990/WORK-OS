"""Local PostgreSQL acceptance test; all database changes roll back."""
from types import SimpleNamespace
from uuid import uuid4
import pytest

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.storage import LocalStorageBackend
from app.main import create_app
from app.modules.evidence.models import EvidenceLink
from app.modules.evidence.router import get_storage
from app.modules.foundation.deps import CurrentUser, get_current_user
from app.modules.foundation.models import Entity, User
from app.modules.tax_integration import cloud_invoice_import as importer
from app.modules.treasury.models import Invoice


def test_cloud_invoice_local_confirm_rollback(monkeypatch, tmp_path):
    settings = get_settings()
    url = make_url(settings.test_database_url) if settings.test_database_url else None
    if not url or (url.host, url.port, url.database) != ("127.0.0.1", 5439, "workos_v2_test"):
        pytest.skip("requires the dedicated local integration test database")
    header = {"发票状态": "正常", "开票日期": "2026-10-12", "供应商名称": "测试供应商",
              "发票种类": "数电普通发票", "发票代码": "", "合计金额": "100.00",
              "合计税额": "13.00", "价税合计": "113.00"}
    lines = [{"发票号码": "12345678", "开票日期": "2026-10-12", "ename": "测试商品",
              "taxRateText": "13%", "金额": "100.00", "税额": "13.00"}]
    monkeypatch.setattr(importer, "read_invoice_snapshot", lambda *args: (header, lines))
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            transaction = conn.begin()
            try:
                with Session(bind=conn, join_transaction_mode="create_savepoint") as db:
                    user = User(username=uuid4().hex, display_name="验收", password_hash="test-only")
                    entity = Entity(code=uuid4().hex, name="验收主体", tax_id="TEST",
                                    taxpayer_type="general", base_currency="CNY")
                    db.add_all([user, entity])
                    db.flush()
                    actor = CurrentUser(id=user.id, username=user.username, display_name="验收",
                                       email=None, roles=frozenset({"owner"}), ip_address=None)
                    app = create_app(settings)
                    from app.modules.tax_integration.router import router as tax_router
                    app.include_router(tax_router)
                    app.dependency_overrides[get_db] = lambda: db
                    app.dependency_overrides[get_current_user] = lambda: actor
                    app.dependency_overrides[get_storage] = lambda: LocalStorageBackend(tmp_path / "objects")
                    with TestClient(app) as client:
                        base = "/api/v1/tax-integration/cloud-finance"
                        params = dict(entity_id=entity.id, period_id=58, direction="input", number="12345678")
                        response = client.get(base + "/invoice-preview", params=params)
                        assert response.status_code == 200, response.text
                        digest = response.json()["digest"]
                        payload = {**params, "digest": digest, "confirmed": False}
                        assert client.post(base + "/invoice-confirm", json=payload).status_code == 422
                        payload["confirmed"] = True
                        payload["digest"] = "0" * 64
                        assert client.post(base + "/invoice-confirm", json=payload).status_code == 409
                        payload["digest"] = digest
                        response = client.post(base + "/invoice-confirm", json=payload)
                        assert response.status_code == 200, response.text
                        invoice_id = response.json()["invoice_id"]
                        invoice = db.get(Invoice, invoice_id)
                        assert invoice.total_amount == 113 and invoice.evidence_file_id is None
                        assert db.scalar(select(EvidenceLink.id).where(
                            EvidenceLink.target_type == "invoice", EvidenceLink.target_id == str(invoice_id),
                            EvidenceLink.relation_role == "cloud_snapshot"))
                        assert client.post(base + "/invoice-confirm", json=payload).status_code == 409
            finally:
                transaction.rollback()
    finally:
        engine.dispose()
