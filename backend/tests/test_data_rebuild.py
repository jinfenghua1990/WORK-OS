"""Real PostgreSQL regression tests. Requires an isolated migrated workos_v2_test."""
import secrets
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.core.database import build_engine, build_session_factory
from app.core.errors import AppError
from app.core.storage import LocalStorageBackend
from app.modules.coffee import service as coffee
from app.modules.coffee.models import SalesOrderLedger, SalesOrderLedgerLine, Item
from app.modules.data_rebuild import service
from app.modules.evidence import service as evidence
from app.modules.evidence.models import ImportBatch, ImportRawRow, ImportStagedRow, EvidenceLink
from app.modules.foundation.deps import CurrentUser, get_current_user
from app.modules.foundation.models import AuditLog, Currency, Entity, Uom, User
from app.modules.ledger.models import AccountingPeriod
from app.modules.treasury import invoice_import
from app.modules.treasury.models import Invoice, InvoiceLine
from test_invoice_workbook import workbook


@pytest.fixture
def ctx(tmp_path):
    settings = get_settings()
    url = settings.test_database_url or settings.database_url
    if settings.app_env != "test" or make_url(url).database != "workos_v2_test":
        pytest.skip("Only isolated migrated workos_v2_test database may run rebuild tests")
    engine = build_engine(url)
    factory = build_session_factory(engine)
    token = secrets.token_hex(5)
    with factory() as db:
        user = User(username=f"rebuild-{token}", display_name="Rebuild test", password_hash="test-only")
        entity = Entity(code=f"RB-{token}", name=f"本公司-{token}", tax_id=f"TEST{token.upper()}", base_currency="CNY")
        db.add_all([user, entity])
        if not db.get(Currency, "CNY"):
            db.add(Currency(code="CNY", name="人民币", symbol="¥", minor_unit=2))
        if not db.get(Uom, "pcs"):
            db.add(Uom(code="pcs", name="件", decimal_places=0))
        db.commit()
        actor = CurrentUser(user.id, user.username, user.display_name, None, frozenset({"owner"}), None)
        yield db, LocalStorageBackend(tmp_path / "storage"), entity, actor
    engine.dispose()


def invoke(db, storage, entity_id, batch_id, plan, actor):
    return service.execute(db, storage, entity_id, batch_id, plan["fingerprint"], "确认重建", actor)


@pytest.mark.parametrize("direction", ["input", "output"])
def test_invoice_rebuild_original_preserved_and_rollback(ctx, monkeypatch, direction):
    db, storage, entity, actor = ctx
    data = workbook(direction, number=f"2026{secrets.token_hex(4)}123", entity_name=entity.name, entity_tax_id=entity.tax_id)
    draft = invoice_import.preview_upload(db, storage, data, "invoice.xlsx", "application/xlsx", entity.id, direction, actor)
    batch_id = draft["batch_id"]
    assert invoice_import.confirm(db, storage, batch_id, actor)["created"] == 1
    original = db.scalar(select(Invoice).where(Invoice.import_batch_id == batch_id))
    old_id = original.id
    batch = db.get(ImportBatch, batch_id)
    evidence_id = batch.evidence_file_id
    raw = list(db.scalars(select(ImportRawRow.id).where(ImportRawRow.batch_id == batch_id).order_by(ImportRawRow.id)))
    assert raw
    plan = service.preview(db, storage, entity.id, batch_id)
    assert plan["can_rebuild"], plan

    # An injected failure after deleting the derived records must restore the same IDs.
    with monkeypatch.context() as patch:
        def fail(*args, **kwargs):
            raise AppError("TEST_FAILURE", "test", status_code=409)
        patch.setattr(invoice_import, "confirm", fail)
        with pytest.raises(AppError, match="test"):
            invoke(db, storage, entity.id, batch_id, plan, actor)
    assert db.get(Invoice, old_id) is not None
    assert db.get(ImportBatch, batch_id).status == "posted"

    # A later edit invalidates the preview. Regeneration uses the original workbook.
    original = db.get(Invoice, old_id)
    original.remark = "changed after preview"
    db.commit()
    with pytest.raises(AppError) as stale:
        invoke(db, storage, entity.id, batch_id, plan, actor)
    assert stale.value.code == "REBUILD_PREVIEW_STALE"
    plan = service.preview(db, storage, entity.id, batch_id)
    assert plan["can_rebuild"], plan
    result = invoke(db, storage, entity.id, batch_id, plan, actor)
    assert result["removed"] == result["rebuilt"] == 1
    new = db.scalar(select(Invoice).where(Invoice.import_batch_id == batch_id))
    assert new.id != old_id and new.total_amount == Decimal("219.00")
    assert new.remark != "changed after preview"
    assert len(db.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id == new.id)).all()) == 2
    assert list(db.scalars(select(ImportRawRow.id).where(ImportRawRow.batch_id == batch_id).order_by(ImportRawRow.id))) == raw
    assert evidence.download_evidence_bytes(db, storage, evidence_id)[1] == data
    assert db.scalar(select(AuditLog.id).where(AuditLog.action == "data_rebuild.execute", AuditLog.resource_id == str(batch_id)))
    db.add(EvidenceLink(evidence_file_id=evidence_id, target_type="invoice", target_id=str(new.id),
                        relation_role="attachment", created_by=actor.id))
    db.commit()
    blocked = service.preview(db, storage, entity.id, batch_id)
    assert not blocked["can_rebuild"]
    with pytest.raises(AppError):
        invoke(db, storage, entity.id, batch_id, blocked, actor)
    assert db.get(Invoice, new.id) is not None


def test_sales_rebuild_only_selected_batch_and_dispatch_block(ctx):
    db, storage, entity, actor = ctx
    def make_batch(token):
        csv = f"订单号,下单时间,订单状态,货品编码,货品名称,数量,实付金额\n{token},2026-03-02,已完成,SKU-{token},咖啡,2,50\n".encode()
        ef, _ = evidence.archive_evidence_file(db, storage, data=csv, filename="sales.csv", content_type="text/csv",
                                               file_category="import_sales_ledger", entity_id=entity.id, actor=actor)
        batch = ImportBatch(batch_code=f"RB-{token}", entity_id=entity.id, batch_type="sales_ledger",
                            evidence_file_id=ef.id, status="posted", total_rows=1, valid_rows=1,
                            summary_json={}, created_by=actor.id)
        db.add(batch); db.flush()
        raw = ImportRawRow(batch_id=batch.id, row_number=1, raw_data=evidence._parse_tabular_rows(csv, "sales.csv")[0])
        db.add(raw); db.flush()
        db.add(ImportStagedRow(batch_id=batch.id, raw_row_id=raw.id, row_number=1, source_key=token,
                               normalized_data={"biz_date": "2026-03-02", "amount_normalized": "50"},
                               validation_status="valid"))
        db.commit()
        assert coffee.sync_sales_ledger_from_imports(db, entity_id=entity.id, batch_ids=[batch.id], actor=actor).orders_created == 1
        return batch.id
    selected, other = make_batch(secrets.token_hex(5)), make_batch(secrets.token_hex(5))
    old_id = db.scalar(select(SalesOrderLedger.id).where(SalesOrderLedger.import_batch_id == selected))
    other_id = db.scalar(select(SalesOrderLedger.id).where(SalesOrderLedger.import_batch_id == other))
    plan = service.preview(db, storage, entity.id, selected)
    assert plan["can_rebuild"], plan
    result = invoke(db, storage, entity.id, selected, plan, actor)
    assert result["rebuilt"] == result["removed"] == 1
    new = db.scalar(select(SalesOrderLedger).where(SalesOrderLedger.import_batch_id == selected))
    assert new.id != old_id and new.total_sales_amount == Decimal("50")
    assert db.get(SalesOrderLedger, other_id) is not None
    assert db.scalar(select(SalesOrderLedgerLine.qty).where(SalesOrderLedgerLine.sales_order_id == new.id)) == 2
    assert len(db.scalars(select(Item).where(Item.entity_id == entity.id)).all()) == 2
    # A later closed period is also a dependency: no historical reset.
    db.add(AccountingPeriod(entity_id=entity.id, period_ym="2026-04", status="closed"))
    db.commit()
    assert not service.preview(db, storage, entity.id, selected)["can_rebuild"]
    new.dispatch_status = "dispatched"
    db.commit()
    plan = service.preview(db, storage, entity.id, selected)
    assert not plan["can_rebuild"]
    with pytest.raises(AppError):
        invoke(db, storage, entity.id, selected, plan, actor)
    assert db.get(SalesOrderLedger, new.id).dispatch_status == "dispatched"


def test_preview_rejects_non_owner():
    from fastapi.testclient import TestClient
    from app.main import create_app
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(1, "reader", "reader", None, frozenset({"ops_clerk"}), None)
    with TestClient(app) as client:
        assert client.get("/api/v1/system/data-rebuild/batches?entity_id=1").status_code == 403
