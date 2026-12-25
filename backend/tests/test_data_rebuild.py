"""Real PostgreSQL regression tests. Requires an isolated migrated workos_v2_test."""
import secrets
from decimal import Decimal
from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.core.database import build_engine, build_session_factory
from app.core.errors import AppError
from app.core.storage import LocalStorageBackend
from app.modules.coffee import service as coffee
from app.modules.coffee.models import (SalesOrderLedger, SalesOrderLedgerLine, Item, Warehouse, InventoryLot, InventoryMovement, FifoConsumption, SalesDispatch)
from app.modules.coffee.schemas import SalesDispatchBatchRequest
from app.modules.data_rebuild import service
from app.modules.evidence import service as evidence
from app.modules.evidence.models import ImportBatch, ImportRawRow, ImportStagedRow, EvidenceLink, EvidenceFile
from app.modules.foundation.deps import CurrentUser, get_current_user
from app.modules.foundation.models import AuditLog, Currency, Entity, Uom, User
from app.modules.ledger.models import Account, AccountingPeriod, JournalEntry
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
@pytest.mark.parametrize("archived", [False, True])
def test_invoice_rebuild_original_preserved_and_rollback(ctx, monkeypatch, direction, archived):
    monkeypatch.setattr(get_settings(), "raw_db_enabled", archived)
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
    from app.modules.evidence.raw_payloads import RawPayloadReader
    rows = list(db.scalars(select(ImportRawRow).where(ImportRawRow.batch_id == batch_id)))
    assert all((row.raw_archive_ref is not None) == archived for row in rows)
    assert all(RawPayloadReader(storage).read(row) for row in rows)
    from app.modules.evidence.consistency import audit_batch
    assert audit_batch(db, storage, batch, db.get(EvidenceFile, evidence_id))["status"] == "verified"
    from app.modules.business_bridge.router import raw_invoice_fields_for
    expected=raw_invoice_fields_for(db, [original], storage)[(batch_id, original.invoice_no)]
    assert expected
    with monkeypatch.context() as patch:
        def unavailable(*args, **kwargs):
            raise RuntimeError("DB02 offline")
        patch.setattr(RawPayloadReader, "read", unavailable)
        assert raw_invoice_fields_for(db, [original], storage)[(batch_id, original.invoice_no)] == expected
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


def test_r2_sales_upload_recovery_with_multiple_lines_and_replay(ctx):
    from io import BytesIO
    from openpyxl import Workbook
    from app.modules.evidence.sales_template import SALES_HEADERS, SALES_SHEET

    db, storage, entity, actor = ctx
    storage.backend_name = "r2"  # Keep bytes in the isolated fixture.
    token = secrets.token_hex(5)
    book = Workbook()
    sheet = book.active
    sheet.title = SALES_SHEET
    sheet.append(SALES_HEADERS)
    for order, amount in ((1, "12.34"), (1, "1.00"), (2, "5.00")):
        row = {"下单时间": "2026-11-10", "订单编号": f"{token}-{order}", "销售渠道": "测试店",
               "货品编号": token, "货品名称": "咖啡", "数量": "1", "分摊后金额": amount}
        sheet.append([row.get(col, "") for col in SALES_HEADERS])
    data = BytesIO()
    book.save(data)
    ef, _ = evidence.archive_evidence_file(
        db, storage, data=data.getvalue(), filename="sales-202611.xlsx", content_type="application/xlsx",
        file_category="sales_ledger", entity_id=entity.id, actor=actor,
    )
    raw = evidence.process_archived_evidence_file(
        db, storage, evidence_file=ef, batch_type="archive_raw", actor=actor, auto_process=False,
    )
    assert raw.total_rows == 3
    for _ in range(2):
        batch = evidence.process_archived_evidence_file(
            db, storage, evidence_file=ef, batch_type="sales_ledger", actor=actor,
        )
        assert batch.status == "posted"
        assert batch.summary_json["business_sync"]["orders_created"] == 2
        assert batch.summary_json["business_sync"]["lines_created"] == 3
    orders = db.scalars(select(SalesOrderLedger).where(SalesOrderLedger.entity_id == entity.id)).all()
    assert len(orders) == 2
    assert sum(o.total_sales_amount for o in orders) == Decimal("18.34")
    lines = db.scalars(select(SalesOrderLedgerLine).where(
        SalesOrderLedgerLine.sales_order_id.in_([o.id for o in orders]))).all()
    assert len(lines) == 3
    assert len({line.item_id for line in lines}) == 1
    assert len(db.scalars(select(ImportBatch).where(ImportBatch.evidence_file_id == ef.id)).all()) == 2


def make_sales_batch(db, storage, entity, actor, token, *, verified_shipment=False):
    if verified_shipment:
        csv = f"订单号,下单时间,订单状态,货品编码,货品名称,数量,实付金额,实际出库数量,实际出库日期\n{token},2026-03-02,已完成,SKU-{token},咖啡,2,50,2,2026-03-02\n".encode()
    else:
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


def test_sales_detail_warehouse_stock_uses_posted_movements(ctx):
    db, storage, entity, actor = ctx
    batch = make_sales_batch(db, storage, entity, actor, secrets.token_hex(5))
    order = db.scalar(select(SalesOrderLedger).where(SalesOrderLedger.import_batch_id == batch))
    line = db.scalar(select(SalesOrderLedgerLine).where(SalesOrderLedgerLine.sales_order_id == order.id))
    item = db.get(Item, line.item_id)
    sell = Warehouse(entity_id=entity.id, code="SELL", name="可售仓", is_sellable=True)
    hold = Warehouse(entity_id=entity.id, code="HOLD", name="暂存仓", is_sellable=False)
    db.add_all([sell, hold])
    db.flush()
    item.logical_warehouse_id = sell.id
    for n, (warehouse, kind, qty) in enumerate([
        (sell, "purchase_in", "10"), (sell, "outbound", "-4"),
        (sell, "stocktake_gain", "1"), (hold, "purchase_in", "9"),
    ]):
        db.add(InventoryMovement(
            movement_no=f"ST-{secrets.token_hex(6)}", entity_id=entity.id,
            warehouse_id=warehouse.id, item_id=item.id, inventory_type="finished",
            movement_date=date(2026, 3, 2), movement_type=kind, qty_delta=Decimal(qty),
            created_by=actor.id,
        ))
    db.flush()
    result = coffee.serialize_sales_orders(db, [order])[0].lines[0]
    stock = {row.warehouse_id: row for row in result.warehouse_stock}
    assert result.stock_warehouse_id == sell.id
    assert Decimal(stock[sell.id].purchase_in_qty) == 10
    assert Decimal(stock[sell.id].outbound_qty) == 4
    assert Decimal(stock[sell.id].on_hand_qty) == 7
    assert Decimal(result.available_qty) == Decimal(result.sellable_total_qty) == 7
    assert Decimal(stock[hold.id].on_hand_qty) == 9
    assert Decimal(stock[hold.id].available_qty) == 0

@pytest.mark.parametrize("archived", [False, True])
def test_sales_rebuild_only_selected_batch_and_dispatch_block(ctx, archived):
    db, storage, entity, actor = ctx
    selected, other = (make_sales_batch(db, storage, entity, actor, secrets.token_hex(5)) for _ in range(2))
    if archived:
        from app.modules.evidence.archive_admin import change_batch
        from app.modules.evidence.raw_payloads import RawPayloadReader
        row = db.scalar(select(ImportRawRow).where(ImportRawRow.batch_id == selected))
        raw_id, original = row.id, row.raw_data.copy()
        preview = change_batch(db, storage, selected)
        assert preview["applied"] is False and preview["original_verified"] and preview["original_json_bytes"] > 0
        row.raw_data = {"订单号":"corrupt"}
        db.flush()
        with pytest.raises(RuntimeError, match="differ"):
            change_batch(db, storage, selected, apply=True)
        db.rollback()
        assert change_batch(db, storage, selected, apply=True)["applied"]
        db.commit()
        assert db.get(ImportRawRow, raw_id).raw_data == {}
        assert RawPayloadReader(storage).read(db.get(ImportRawRow, raw_id)) == original
        assert change_batch(db, storage, selected, apply=True, restore=True)["applied"]
        db.commit()
        assert db.get(ImportRawRow, raw_id).raw_data == original
        assert change_batch(db, storage, selected, apply=True)["applied"]
        db.commit()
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


def test_linked_invoice_preserves_id_and_blocks_amount_changes(ctx):
    db, storage, entity, actor = ctx
    data = workbook("input", number=f"2026{secrets.token_hex(4)}456", entity_name=entity.name, entity_tax_id=entity.tax_id)
    b = invoice_import.preview_upload(db, storage, data, "invoice.xlsx", "application/xlsx", entity.id, "input", actor)["batch_id"]
    invoice_import.confirm(db, storage, b, actor)
    invoice = db.scalar(select(Invoice).where(Invoice.import_batch_id == b))
    iid = invoice.id
    line_ids = list(db.scalars(select(InvoiceLine.id).where(InvoiceLine.invoice_id == iid).order_by(InvoiceLine.id)))
    attachment = EvidenceLink(evidence_file_id=db.get(ImportBatch, b).evidence_file_id, target_type="invoice",
                              target_id=str(iid), relation_role="attachment", created_by=actor.id)
    db.add(attachment)
    invoice.remark = "wrong description"
    db.commit()
    link_id = attachment.id
    assert not service.preview(db, storage, entity.id, b)["can_rebuild"]
    plan = service.preview(db, storage, entity.id, b, "preserve")
    assert plan["can_rebuild"], plan
    assert plan["changed_rows"] == 1
    out = service.execute(db, storage, entity.id, b, plan["fingerprint"], "确认重建", actor, "preserve")
    assert out["removed"] == 0 and out["preserved_ids"] == 1
    assert db.get(Invoice, iid).remark != "wrong description"
    assert db.get(EvidenceLink, link_id).target_id == str(iid)
    assert list(db.scalars(select(InvoiceLine.id).where(InvoiceLine.invoice_id == iid).order_by(InvoiceLine.id))) == line_ids
    db.get(Invoice, iid).total_amount = Decimal("220")
    db.commit()
    plan = service.preview(db, storage, entity.id, b, "preserve")
    assert not plan["can_rebuild"]
    assert any("金额" in msg for msg in plan["blockers"])


def test_linked_sales_verified_fifo_journal_and_preserved_ids(ctx):
    db, storage, entity, actor = ctx
    b = make_sales_batch(db, storage, entity, actor, secrets.token_hex(5), verified_shipment=True)
    order = db.scalar(select(SalesOrderLedger).where(SalesOrderLedger.import_batch_id == b))
    line = db.scalar(select(SalesOrderLedgerLine).where(SalesOrderLedgerLine.sales_order_id == order.id))
    warehouse = Warehouse(entity_id=entity.id, code="RB", name="重建测试仓", warehouse_type="owned")
    db.add(warehouse)
    db.add(AccountingPeriod(entity_id=entity.id, period_ym="2026-03", status="open"))
    for code, name, category, side in (("5401", "主营业务成本", "cost", "debit"), ("1405", "库存商品", "asset", "debit")):
        if not db.scalar(select(Account.id).where(Account.code == code)):
            db.add(Account(code=code, name=name, category=category, normal_side=side))
    db.flush()
    lot = InventoryLot(lot_no=f"RB-{secrets.token_hex(5)}", entity_id=entity.id, warehouse_id=warehouse.id,
                       item_id=line.item_id, receipt_date=date(2026, 3, 1), source_type="opening",
                       unit_cost=Decimal("10"), original_qty=Decimal("5"), remaining_qty=Decimal("5"),
                       created_by=actor.id)
    db.add(lot)
    db.commit()
    result = coffee.dispatch_sales_orders(db, SalesDispatchBatchRequest(entity_id=entity.id, warehouse_id=warehouse.id,
                                              sales_order_ids=[order.id], allow_negative=False), actor)
    assert result.dispatched_count == 1
    dispatch = db.scalar(select(SalesDispatch).where(SalesDispatch.sales_order_id == order.id))
    movement = db.scalar(select(InventoryMovement).where(InventoryMovement.source_id == str(order.id), InventoryMovement.source_type == "sales_order"))
    consumption = db.scalar(select(FifoConsumption).where(FifoConsumption.movement_id == movement.id))
    journal = db.get(JournalEntry, dispatch.journal_entry_id)
    assert journal.total_base_debit == 20 and lot.remaining_qty == 3
    # Missing/mismatched dispatch documents never count as verified accounting outbound.
    from app.modules.accountant_pack.service import get_monthly_overview
    report = get_monthly_overview(db, entity.id, 2026, 3)
    assert Decimal(report["summary"]["outbound_qty_total"]) == 2
    assert not any(w["code"] == "OUTBOUND_DOCUMENT_MISSING" for w in report["warnings"])
    dispatch.dispatch_date = date(2026, 3, 3)
    db.flush()
    report = get_monthly_overview(db, entity.id, 2026, 3)
    assert Decimal(report["summary"]["outbound_qty_total"]) == 0
    assert any(w["code"] == "OUTBOUND_DOCUMENT_MISSING" for w in report["warnings"])
    order_out = coffee.serialize_sales_orders(db, [order])[0]
    assert order_out.dispatch_status == "error" and order_out.gross_profit is None
    dispatch.dispatch_date = date(2026, 3, 2)
    db.flush()
    old_ids = order.id, line.id, dispatch.id, movement.id, consumption.id, journal.id
    # Simulate a legacy summary mismatch, leaving source truth and postings untouched.
    order.total_sales_amount = Decimal("1")
    order.total_paid_amount = Decimal("1")
    line.line_amount = Decimal("1")
    line.unit_price = Decimal("0.5")
    dispatch.total_cogs_cost = Decimal("1")
    db.commit()
    assert not service.preview(db, storage, entity.id, b)["can_rebuild"]
    plan = service.preview(db, storage, entity.id, b, "preserve")
    assert plan["can_rebuild"], plan
    assert plan["changed_rows"] == 3
    out = service.execute(db, storage, entity.id, b, plan["fingerprint"], "确认重建", actor, "preserve")
    assert out["preserved_ids"] == 1 and out["removed"] == 0
    assert (order.id, line.id, dispatch.id, movement.id, consumption.id, journal.id) == old_ids
    assert order.total_sales_amount == order.total_paid_amount == 50
    assert line.line_amount == 50 and line.unit_price == 25
    assert dispatch.total_cogs_cost == movement.total_cost == consumption.cost_total == journal.total_base_debit == 20
    assert lot.remaining_qty == 3
    # Changing the FIFO facts must block, never recalculate a posted journal.
    movement.total_cost = Decimal("19")
    db.commit()
    plan = service.preview(db, storage, entity.id, b, "preserve")
    assert not plan["can_rebuild"]
    assert any("库存批次扣减数量或成本与现有库存流水不平" in msg for msg in plan["blockers"])
    with pytest.raises(AppError):
        service.execute(db, storage, entity.id, b, plan["fingerprint"], "确认重建", actor, "preserve")
    assert db.get(JournalEntry, journal.id).total_base_debit == 20


def test_dual_bank_display_uses_only_business_db(ctx, monkeypatch):
    from types import SimpleNamespace
    from app.modules.evidence.raw_payloads import RawPayloadReader
    from app.modules.treasury.service import _bank_original_rows
    db, storage, entity, actor=ctx
    token=secrets.token_hex(5)
    monkeypatch.setattr(get_settings(),"raw_db_enabled",True)
    data=f"交易日期,收支方向,金额,币种,流水号,摘要\n2026-12-01,收入,12.30,CNY,{token},测试\n".encode()
    batch, ef, _ = evidence.create_import_batch_from_upload(
        db,storage,data=data,filename="bank.csv",content_type="text/csv",
        batch_type="bank_statement",entity_id=entity.id,actor=actor)
    staged=db.scalar(select(ImportStagedRow).where(ImportStagedRow.batch_id==batch.id))
    assert staged.normalized_data["bank_display_v1"]
    tx=SimpleNamespace(id=1,import_batch_id=batch.id,source_key=staged.source_key,evidence_file_id=ef.id)
    original=_bank_original_rows(db,[tx],storage)
    assert original[1][1][2]=="12.30"
    def blocked(*args,**kwargs):
        raise RuntimeError("DB02 and R2 unavailable")
    monkeypatch.setattr(RawPayloadReader,"read",blocked)
    monkeypatch.setattr(storage,"get_bytes",blocked)
    assert _bank_original_rows(db,[tx],storage)==original

@pytest.mark.parametrize("archived", [False, True])
def test_erp_receipt_original_archived_on_import_only(ctx, monkeypatch, archived):
    from app.modules.coffee import receipt_service
    from app.modules.coffee.models import GoodsReceipt
    from app.modules.evidence.models import EvidenceFile
    from app.modules.evidence.raw_payloads import RawPayloadReader

    monkeypatch.setattr(get_settings(), "raw_db_enabled", archived)
    db, storage, entity, actor = ctx
    warehouse = Warehouse(entity_id=entity.id, code="ER", name="采购凭证测试", warehouse_type="owned")
    db.add(warehouse)
    db.commit()
    number = secrets.token_hex(8)
    data = ("申请单号,货品编号,入库数量,采购总金额,入库日期,往来单位\n"
            f"{number},SKU-{number},2,24,2026-03-01,供应商\n").encode()
    kwargs = dict(entity_id=entity.id, warehouse_id=warehouse.id, raw_bytes=data,
                  filename="receipt.csv", auto_confirm=False, actor=actor, storage=storage)
    assert receipt_service.import_erp_goods_receipts(db, dry_run=True, **kwargs)["new_count"] == 1
    assert db.scalar(select(EvidenceFile).where(EvidenceFile.entity_id == entity.id)) is None
    result = receipt_service.import_erp_goods_receipts(db, dry_run=False, **kwargs)
    assert result["created"] == 1
    ev = db.get(EvidenceFile, result["evidence_file_id"])
    assert storage.get_bytes(ev.object_key, expected_sha256=ev.sha256) == data
    receipt = db.scalar(select(GoodsReceipt).where(GoodsReceipt.entity_id == entity.id))
    assert receipt.evidence_file_id == ev.id and receipt.status == "draft"
    raw = db.scalar(select(ImportRawRow).where(ImportRawRow.batch_id == result["import_batch_id"]))
    assert (raw.raw_archive_ref is not None) == archived
    assert RawPayloadReader(storage).read(raw)["申请单号"] == number
    from app.modules.evidence.consistency import audit_batch
    assert audit_batch(db, storage, db.get(ImportBatch, result["import_batch_id"]), ev)["status"] == "verified"
    assert db.scalar(select(EvidenceLink.id).where(EvidenceLink.evidence_file_id == ev.id,
                  EvidenceLink.target_type == "goods_receipt", EvidenceLink.target_id == str(receipt.id)))
    again = receipt_service.import_erp_goods_receipts(db, dry_run=False, **kwargs)
    assert again["created"] == 0 and again["import_batch_id"] == result["import_batch_id"]

def test_bank_composite_identity_across_imports(ctx, monkeypatch):
    from app.modules.treasury import service as treasury
    from app.modules.treasury.models import BankTransaction
    monkeypatch.setattr(get_settings(), "raw_db_enabled", True)
    db, storage, entity, actor = ctx
    if not db.scalar(select(Account.id).where(Account.code == "1002")):
        db.add(Account(code="1002", name="银行存款", category="asset", normal_side="debit"))
        db.commit()
    serial = secrets.token_hex(8)
    header = "交易日期,交易时间,流水号,本方账户,收支方向,金额,币种,摘要\n"
    def row(second, account="001", amount="12.30"):
        return f"2026-03-01,12:00:{second},{serial},{account},收入,{amount},CNY,测试\n"
    def upload(body):
        return evidence.create_import_batch_from_upload(db, storage, data=(header+body).encode(),
             filename="bank.csv", content_type="text/csv", batch_type="bank_statement",
             entity_id=entity.id, actor=actor)[0]
    first = upload(row("01") + row("02") + row("01", "002") + row("01", amount="12.300"))
    evidence.confirm_and_post_import_batch(db, batch_id=first.id, note=None,
                                          acknowledge_warnings=True, actor=actor)
    second = upload(row("01") + row("03"))
    evidence.confirm_and_post_import_batch(db, batch_id=second.id, note=None,
                                          acknowledge_warnings=True, actor=actor)
    result = treasury.sync_from_posted_imports(db, entity_id=entity.id, actor=actor)
    assert result.bank_transactions_created == 4
    transactions = list(db.scalars(select(BankTransaction).where(BankTransaction.entity_id == entity.id)))
    assert len(transactions) == 4 and len({tx.source_key for tx in transactions}) == 4
    assert all(tx.source_key.startswith("bank:v2:") for tx in transactions)
    assert treasury.sync_from_posted_imports(db, entity_id=entity.id, actor=actor).bank_transactions_created == 0
    # Missing seconds must never silently auto-deduplicate a repeated serial.
    incomplete = upload(row("04").replace("12:00:04", "") * 2)
    assert incomplete.error_rows == 1


def test_original_consistency_and_unreferenced_candidates(ctx, monkeypatch):
    from app.modules.evidence.consistency import audit_batch, audit_batches, unreferenced_chunks
    from app.modules.evidence.raw_payloads import prepare_payloads
    monkeypatch.setattr(get_settings(), "raw_db_enabled", True)
    db, storage, entity, actor = ctx
    token = secrets.token_hex(8)
    data = f"交易日期,交易时间,流水号,本方账户,收支方向,金额\n2026-03-01,12:00:01,{token},001,收入,12.30\n".encode()
    batch, ef, _ = evidence.create_import_batch_from_upload(db, storage, data=data,
        filename="bank.csv", content_type="text/csv", batch_type="bank_statement", entity_id=entity.id, actor=actor)
    report = audit_batch(db, storage, batch, ef)
    assert report["status"] == "verified" and report["archived_rows"] == 1
    assert audit_batches(db, storage, after_id=batch.id - 1, limit=1)["items"][0]["status"] == "verified"
    raw = db.scalar(select(ImportRawRow).where(ImportRawRow.batch_id == batch.id))
    ref = raw.raw_archive_ref
    raw.raw_archive_ref = {**ref, "batch_token": "0" * 64}
    db.flush()
    result = audit_batch(db, storage, batch, ef)
    assert result["status"] == "inconsistent" and "RAW_BATCH_TOKEN_MISMATCH" in result["issues"]
    db.rollback()
    assert audit_batch(db, storage, batch, ef)["status"] == "verified"

    # A deliberately unreferenced, append-only test chunk is only a candidate.
    extra = prepare_payloads(batch.id, [{"test": token}], enabled=True,
        batch_code=batch.batch_code, file_sha256=ef.sha256)[0][1]["sha256"]
    before = f"{int(extra, 16) - 1:064x}"
    result = unreferenced_chunks(db, after_sha=before, limit=1)
    assert result["read_only"] and result["scanned_chunks"] == 1
    assert result["candidates"] == [{"batch_id": batch.id, "sha256": extra}]
    before = f"{int(ref['sha256'], 16) - 1:064x}"
    assert not unreferenced_chunks(db, after_sha=before, limit=1)["candidates"]

    # Missing original is reported; the audit never clears the business references.
    storage._resolve_key(ef.object_key).unlink()
    result = audit_batch(db, storage, batch, ef)
    assert "FILE_UNAVAILABLE_OR_CORRUPT" in result["issues"]
    assert db.get(ImportRawRow, raw.id) is not None


def test_db02_write_failure_rolls_back_new_business_import(ctx, monkeypatch):
    from app.modules.evidence.raw_db import RawDatabase
    from app.modules.coffee import receipt_service
    from app.modules.coffee.models import GoodsReceipt
    db, storage, entity, actor = ctx
    monkeypatch.setattr(get_settings(), "raw_db_enabled", True)
    token = secrets.token_hex(8)
    warehouse = Warehouse(entity_id=entity.id, code="FAIL", name="故障测试仓", warehouse_type="owned")
    db.add(warehouse)
    db.commit()
    data = ("申请单号,货品编号,入库数量,采购总金额,入库日期,往来单位\n"
            f"{token},SKU-{token},2,24,2026-03-01,供应商\n").encode()
    def offline(*args, **kwargs):
        raise RuntimeError("simulated DB02 unavailable")
    with monkeypatch.context() as patch:
        patch.setattr(RawDatabase, "put_chunks", offline)
        with pytest.raises(AppError) as exc:
            receipt_service.import_erp_goods_receipts(db, entity_id=entity.id, warehouse_id=warehouse.id,
                raw_bytes=data, filename="receipt.csv", dry_run=False, auto_confirm=False,
                actor=actor, storage=storage)
        assert exc.value.code == "RAW_ARCHIVE_WRITE_FAILED"
        db.rollback()
        assert db.scalar(select(GoodsReceipt.id).where(GoodsReceipt.entity_id == entity.id)) is None
        assert db.scalar(select(ImportBatch.id).where(ImportBatch.entity_id == entity.id)) is None
    result = receipt_service.import_erp_goods_receipts(db, entity_id=entity.id, warehouse_id=warehouse.id,
        raw_bytes=data, filename="receipt.csv", dry_run=False, auto_confirm=False, actor=actor, storage=storage)
    assert result["created"] == 1
    receipt = db.scalar(select(GoodsReceipt).where(GoodsReceipt.entity_id == entity.id))
    assert receipt.status == "draft"
    batch = db.get(ImportBatch, result["import_batch_id"])
    from app.modules.evidence.consistency import audit_batch
    ef = db.get(EvidenceFile, batch.evidence_file_id)
    with monkeypatch.context() as patch:
        patch.setattr(RawDatabase, "read_chunks", offline)
        report = audit_batch(db, storage, batch, ef)
        assert report["status"] != "verified"
        assert "RAW_DATABASE_UNAVAILABLE_OR_CORRUPT" in report["issues"]
        assert db.get(GoodsReceipt, receipt.id).status == "draft"
    assert audit_batch(db, storage, batch, ef)["status"] == "verified"



def test_manual_cleanup_sales_preserves_originals_and_reimports(ctx):
    from io import BytesIO
    from openpyxl import Workbook
    from app.modules.data_rebuild import cleanup
    from app.modules.evidence.sales_template import SALES_HEADERS, SALES_SHEET

    db, storage, entity, actor = ctx
    storage.backend_name = "r2"  # isolated local storage fixture
    token = secrets.token_hex(5)
    book = Workbook()
    sheet = book.active
    sheet.title = SALES_SHEET
    sheet.append(SALES_HEADERS)
    for order in (1, 2):
        row = {"下单时间": "2026-11-10", "订单编号": f"{token}-{order}", "销售渠道": "测试店",
               "货品编号": token, "货品名称": "咖啡", "数量": "1", "分摊后金额": "12.34"}
        sheet.append([row.get(col, "") for col in SALES_HEADERS])
    buffer = BytesIO()
    book.save(buffer)
    data = buffer.getvalue()
    ef, _ = evidence.archive_evidence_file(db, storage, data=data, filename="cleanup-sales.xlsx",
        content_type="application/xlsx", file_category="sales_ledger", entity_id=entity.id, actor=actor)
    raw_batch = evidence.process_archived_evidence_file(db, storage, evidence_file=ef,
        batch_type="archive_raw", actor=actor, auto_process=False)
    batch = evidence.process_archived_evidence_file(db, storage, evidence_file=ef,
        batch_type="sales_ledger", actor=actor)
    assert batch.status == "posted"
    raw_ids = list(db.scalars(select(ImportRawRow.id).where(ImportRawRow.batch_id.in_([raw_batch.id, batch.id])).order_by(ImportRawRow.id)))
    item_ids = list(db.scalars(select(Item.id).where(Item.entity_id == entity.id)))
    plan = cleanup.preview(db, entity.id, "sales_ledger", [ef.id])
    assert plan["can_cleanup"], plan
    assert plan["deleted"]["sales_order_ledger"] == 2
    params = dict(entity_id=entity.id, category="sales_ledger", file_ids=[ef.id],
                  fingerprint=plan["fingerprint"], confirmation=cleanup.CONFIRMATION,
                  reason="隔离测试", source_backup_confirmed=True, actor=actor)
    # Stale confirmation must be refused before any removal.
    order = db.scalar(select(SalesOrderLedger).where(SalesOrderLedger.import_batch_id == batch.id).limit(1))
    order.total_sales_amount += Decimal("1")
    db.commit()
    with pytest.raises(AppError) as e:
        cleanup.execute(db, **params)
    assert e.value.code == "CLEANUP_STALE"
    plan = cleanup.preview(db, entity.id, "sales_ledger", [ef.id])
    params["fingerprint"] = plan["fingerprint"]
    with pytest.raises(AppError):
        cleanup.execute(db, **{**params, "source_backup_confirmed": False})
    assert db.get(SalesOrderLedger, order.id) is not None
    out = cleanup.execute(db, **params)
    assert out["ok"] and out["originals_retained"]
    assert db.get(ImportBatch, batch.id).status == "rejected"
    assert db.get(ImportBatch, raw_batch.id).status == "uploaded"
    assert list(db.scalars(select(ImportRawRow.id).where(ImportRawRow.batch_id.in_([raw_batch.id, batch.id])).order_by(ImportRawRow.id))) == raw_ids
    assert evidence.download_evidence_bytes(db, storage, ef.id)[1] == data
    assert list(db.scalars(select(Item.id).where(Item.entity_id == entity.id))) == item_ids
    assert not db.scalars(select(SalesOrderLedger).where(SalesOrderLedger.entity_id == entity.id)).all()
    assert not cleanup.preview(db, entity.id, "sales_ledger", [ef.id])["can_cleanup"]
    replay = evidence.process_archived_evidence_file(db, storage, evidence_file=ef,
        batch_type="sales_ledger", actor=actor)
    assert replay.id != batch.id and replay.status == "posted"
    assert len(db.scalars(select(SalesOrderLedger).where(SalesOrderLedger.entity_id == entity.id)).all()) == 2


def test_manual_cleanup_receipt_reimports_and_preserves_item(ctx):
    from app.modules.data_rebuild import cleanup
    from app.modules.coffee import receipt_service
    from app.modules.coffee.models import GoodsReceipt, PurchaseSource

    db, storage, entity, actor = ctx
    wh = Warehouse(entity_id=entity.id, code="CR", name="采购清理测试", warehouse_type="owned")
    db.add(wh)
    db.commit()
    token = secrets.token_hex(5)
    data = ("申请单号,货品编号,入库数量,采购总金额,入库日期,往来单位\n"
            f"{token},SKU-{token},2,24,2026-11-01,供应商\n").encode()
    kwargs = dict(entity_id=entity.id, warehouse_id=wh.id, raw_bytes=data, filename="cleanup-receipt.csv",
                  dry_run=False, auto_confirm=True, actor=actor, storage=storage)
    original = receipt_service.import_erp_goods_receipts(db, **kwargs)
    fid, bid = original["evidence_file_id"], original["import_batch_id"]
    plan = cleanup.preview(db, entity.id, "purchase_finished", [fid])
    assert plan["can_cleanup"], plan
    assert plan["deleted"]["goods_receipts"] == plan["deleted"]["inventory_lots"] == 1
    item_id = db.scalar(select(Item.id).where(Item.entity_id == entity.id))
    out = cleanup.execute(db, entity_id=entity.id, category="purchase_finished", file_ids=[fid],
                          fingerprint=plan["fingerprint"], confirmation=cleanup.CONFIRMATION,
                          reason="隔离测试", source_backup_confirmed=True, actor=actor)
    assert out["ok"] and db.get(Item, item_id) is not None and db.get(Warehouse, wh.id) is not None
    assert not db.scalars(select(GoodsReceipt).where(GoodsReceipt.entity_id == entity.id)).all()
    assert not db.scalars(select(PurchaseSource).where(PurchaseSource.entity_id == entity.id)).all()
    assert not db.scalars(select(InventoryLot).where(InventoryLot.entity_id == entity.id)).all()
    assert db.get(ImportBatch, bid).status == "rejected"
    assert evidence.download_evidence_bytes(db, storage, fid)[1] == data
    replay = receipt_service.import_erp_goods_receipts(db, **kwargs)
    assert replay["created"] == 1 and replay["import_batch_id"] != bid
    assert len(db.scalars(select(InventoryLot).where(InventoryLot.entity_id == entity.id)).all()) == 1


@pytest.mark.parametrize("layers", [["business","originals","r2"], ["business","originals"], ["r2"]])
def test_selective_three_layer_cleanup(ctx, monkeypatch, layers):
    from io import BytesIO
    from openpyxl import Workbook
    from app.modules.data_rebuild import layer_cleanup
    from app.modules.evidence.raw_db import chunks, get_raw_engine
    from app.modules.evidence.sales_template import SALES_HEADERS, SALES_SHEET

    db, storage, entity, actor = ctx
    monkeypatch.setattr(get_settings(), "raw_db_enabled", True)
    storage.backend_name = "r2"  # isolated local stand-in, never production R2
    token = secrets.token_hex(5)
    book = Workbook()
    sheet = book.active
    sheet.title = SALES_SHEET
    sheet.append(SALES_HEADERS)
    row = {"下单时间":"2026-11-10", "订单编号":token, "销售渠道":"测试店",
           "货品编号":token, "货品名称":"咖啡", "数量":"1", "分摊后金额":"10"}
    sheet.append([row.get(col, "") for col in SALES_HEADERS])
    buf = BytesIO()
    book.save(buf)
    data = buf.getvalue()
    ef, _ = evidence.archive_evidence_file(db, storage, data=data, filename="layers-sales.xlsx",
        content_type="application/xlsx", file_category="sales_ledger", entity_id=entity.id, actor=actor)
    raw_batch = evidence.process_archived_evidence_file(db, storage, evidence_file=ef,
        batch_type="archive_raw", actor=actor, auto_process=False)
    batch = evidence.process_archived_evidence_file(db, storage, evidence_file=ef,
        batch_type="sales_ledger", actor=actor)
    fid, key, bids = ef.id, ef.object_key, [raw_batch.id, batch.id]
    raw_engine = get_raw_engine()
    with raw_engine.connect() as conn:
        old_chunks = set(conn.scalars(select(chunks.c.sha256).where(chunks.c.batch_id.in_(bids))))
    assert old_chunks
    plan = layer_cleanup.preview(db, storage, entity.id, "sales_ledger", [fid], layers)
    assert plan["can_cleanup"], plan
    if "originals" in layers:
        def unavailable():
            raise RuntimeError("test cleanup account offline")
        with monkeypatch.context() as patch:
            patch.setattr(layer_cleanup, "_originals_cleanup_engine", unavailable)
            blocked = layer_cleanup.preview(db, storage, entity.id, "sales_ledger", [fid], layers)
            assert not blocked["can_cleanup"]
            assert storage.exists(key)
            assert db.get(ImportBatch, batch.id) is not None
    args = dict(entity_id=entity.id,category="sales_ledger",file_ids=[fid],layers=layers,
        fingerprint=plan["fingerprint"],confirmation=layer_cleanup.CONFIRMATION,
        reason="隔离测试",source_backup_confirmed=True,actor=actor)
    with pytest.raises(AppError):
        layer_cleanup.execute(db, storage, **{**args,"fingerprint":"0"*64})
    assert storage.exists(key)
    out = layer_cleanup.execute(db, storage, **args)
    assert out["ok"], out
    assert all(out["layer_status"][layer]=="done" for layer in layers)
    assert storage.exists(key) == ("r2" not in layers)
    assert (db.get(EvidenceFile,fid) is None) == (len(layers)==3)
    assert bool(db.scalar(select(SalesOrderLedger.id).where(SalesOrderLedger.entity_id==entity.id))) == ("business" not in layers)
    with raw_engine.connect() as conn:
        remaining = set(conn.scalars(select(chunks.c.sha256).where(chunks.c.sha256.in_(old_chunks))))
    assert remaining == (set() if "originals" in layers else old_chunks)
    assert db.scalar(select(Item.id).where(Item.entity_id==entity.id))
    if "originals" in layers:
        assert not db.scalar(select(ImportBatch.id).where(ImportBatch.id.in_(bids)))
        if len(layers)==3:
            ef, _ = evidence.archive_evidence_file(db, storage, data=data, filename="layers-sales.xlsx",
                content_type="application/xlsx", file_category="sales_ledger", entity_id=entity.id, actor=actor)
            assert ef.id != fid
        else:
            ef = db.get(EvidenceFile,fid)
        replay = evidence.process_archived_evidence_file(db, storage, evidence_file=ef, batch_type="sales_ledger", actor=actor)
        assert replay.status=="posted" and replay.id not in bids


@pytest.mark.parametrize("name, project, allowed", [
    ("workos_originals_cleanup", "zkklsljbsnxxdjaydbxt", True),
    ("workos_originals_app", "zkklsljbsnxxdjaydbxt", False),
    ("workos_originals_migrator", "zkklsljbsnxxdjaydbxt", False),
    ("workos_originals_cleanup", "moltgkfigzzpnpcbhmxt", False),
])
def test_cleanup_target_is_distinct_and_limited_to_originals(name, project, allowed):
    from sqlalchemy.engine import make_url
    from app.core.deployment_targets import validate_raw_cleanup_target

    runtime = make_url(
        "postgresql+psycopg://workos_originals_app@db.zkklsljbsnxxdjaydbxt.supabase.co/postgres?sslmode=require"
    )
    candidate = f"postgresql+psycopg://{name}@db.{project}.supabase.co/postgres?sslmode=require"
    if allowed:
        assert validate_raw_cleanup_target(candidate, runtime).username == name
    else:
        with pytest.raises(ValueError):
            validate_raw_cleanup_target(candidate, runtime)
