"""Isolated regression tests for 2026-12-27 audit report fixes:
H-10 (reset provenance protection), H-1 (payroll reversal & migration reconciliation),
M-2 (closing P&L regeneration after reversal), H-2/H-3/M-21 (draft preview binding, TTL, actor, tax_id, payee/reviewer),
H-4 (treasury create_invoice tax recomputation & red invoice guard), and H-9 (void status update on re-import).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.core.errors import AppError
from app.modules.business_bridge.models import alloc as biz_alloc
from app.modules.coffee.models import (
    CoffeePurchaseFinanceLink,
    GoodsReceipt,
    InventoryMovement,
    PurchaseOrder,
    PurchaseSource,
    SalesDispatch,
    Stocktake,
)
from app.modules.data_rebuild import service as rebuild_service
from app.modules.evidence.models import EvidenceFile, EvidenceLink, ImportBatch, ImportRawRow, ImportStagedRow
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import AuditLog, BusinessLine, Currency, Entity, Party, User
from app.modules.ledger import payroll_assets, service as ledger_service
from app.modules.ledger.models import Account, AccountingPeriod, ApprovalRequest, JournalEntry, JournalLine, SubledgerItem, SubledgerSettlement
from app.modules.ledger.router import create_close_pnl_voucher
from app.modules.ledger.schemas import JournalEntryCreateRequest, JournalLineIn
from app.modules.projects.models import ExhibitionContract, ExhibitionInvoiceLink, ExhibitionProject
from app.modules.tax_integration import cloud_invoice_import, lemon_invoice
from app.modules.treasury import invoice_import, service as treasury_service
from app.modules.treasury.models import (
    BankTransaction,
    BankTxAllocation,
    ExpenseAllocation,
    Invoice,
    InvoiceLine,
    InvoiceSubledgerLink,
    InvoiceTaxEvent,
    OperatingExpense,
    PersonalAdvance,
    PersonalAdvanceItem,
    TaxReconciliationPeriod,
)
from app.modules.treasury.schemas import InvoiceCreateRequest, InvoiceLineIn


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type, _compiler, **_kw):
    return "INTEGER"


def _make_session():
    engine = create_engine("sqlite:///:memory:")
    tables = (
        User.__table__,
        Currency.__table__,
        Entity.__table__,
        BusinessLine.__table__,
        Party.__table__,
        AuditLog.__table__,
        Account.__table__,
        AccountingPeriod.__table__,
        ApprovalRequest.__table__,
        EvidenceFile.__table__,
        EvidenceLink.__table__,
        ImportBatch.__table__,
        ImportRawRow.__table__,
        ImportStagedRow.__table__,
        JournalEntry.__table__,
        JournalLine.__table__,
        SubledgerItem.__table__,
        SubledgerSettlement.__table__,
        Invoice.__table__,
        InvoiceLine.__table__,
        InvoiceSubledgerLink.__table__,
        InvoiceTaxEvent.__table__,
        OperatingExpense.__table__,
        ExpenseAllocation.__table__,
        PersonalAdvance.__table__,
        PersonalAdvanceItem.__table__,
        BankTransaction.__table__,
        BankTxAllocation.__table__,
        TaxReconciliationPeriod.__table__,
        biz_alloc,
        PurchaseSource.__table__,
        PurchaseOrder.__table__,
        GoodsReceipt.__table__,
        InventoryMovement.__table__,
        Stocktake.__table__,
        SalesDispatch.__table__,
        CoffeePurchaseFinanceLink.__table__,
        ExhibitionProject.__table__,
        ExhibitionContract.__table__,
        ExhibitionInvoiceLink.__table__,
    )
    for tbl in tables:
        tbl.create(bind=engine, checkfirst=True)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)()


def _owner(uid: int = 1) -> CurrentUser:
    return CurrentUser(
        id=uid,
        username=f"owner{uid}",
        display_name=f"Owner {uid}",
        email=f"owner{uid}@test.local",
        roles={"owner", "finance_approver"},
        ip_address="127.0.0.1",
    )


def test_h10_reset_hard_blocks_production_and_preserves_provenance(monkeypatch):
    monkeypatch.setenv("ALLOW_TEST_DATA_RESET", "true")
    fake_db = MagicMock()

    with patch("app.core.config.get_settings", return_value=SimpleNamespace(app_env="production")):
        with pytest.raises(AppError) as exc_info:
            rebuild_service.reset_business_data(fake_db, confirmation=rebuild_service.RESET_CONFIRMATION, actor=_owner())
        assert exc_info.value.code == "RESET_DISABLED"
        assert exc_info.value.status_code == 403
        fake_db.execute.assert_not_called()

    executed_sql: list[str] = []

    def _record_exec(stmt, params=None):
        executed_sql.append(str(stmt))
        return SimpleNamespace(rowcount=1, all=lambda: [])

    fake_db.execute.side_effect = _record_exec
    with (
        patch("app.core.config.get_settings", return_value=SimpleNamespace(app_env="test")),
        patch.object(rebuild_service, "write_audit_log"),
    ):
        out = rebuild_service.reset_business_data(
            fake_db, confirmation=rebuild_service.RESET_CONFIRMATION, actor=_owner()
        )
    assert out["ok"] is True
    assert out["provenance_preserved"] is True
    joined = "\n".join(executed_sql)
    assert "DELETE FROM public.import_raw_rows" not in joined
    assert "DELETE FROM public.import_batches" not in joined
    assert "DELETE FROM public.evidence_files" not in joined
    assert "UPDATE public.import_batches" in joined


def test_h1_payroll_overview_nets_reversed_vouchers_to_zero():
    db = _make_session()
    try:
        actor = _owner()
        db.add_all([
            User(id=1, username="owner1", display_name="Owner", password_hash="x"),
            Currency(code="CNY", name="人民币", symbol="¥", minor_unit=2, is_active=True),
            Entity(id=1, code="E1", name="测试主体", tax_id="91330100MA11111111", base_currency="CNY"),
            AccountingPeriod(id=1, entity_id=1, period_ym="2026-10", status="open"),
            Account(id=101, code="5602001", name="管理费用-工资", category="expense", normal_side="debit", is_active=True),
            Account(id=102, code="5602020", name="管理费用-社保", category="expense", normal_side="debit", is_active=True),
            Account(id=103, code="2211001", name="应付职工薪酬-工资", category="liability", normal_side="credit", is_active=True),
            Account(id=104, code="2211002", name="应付职工薪酬-社保", category="liability", normal_side="credit", is_active=True),
            Account(id=105, code="1002", name="银行存款", category="asset", normal_side="debit", is_active=True),
        ])
        db.commit()

        accrual = ledger_service.create_journal_entry(
            db,
            JournalEntryCreateRequest(
                entity_id=1,
                entry_date=date(2026, 10, 25),
                entry_type="auto",
                description="计提10月工资与社保",
                source_type="payroll_test",
                source_id="1",
                lines=[
                    JournalLineIn(account_id=101, memo="计提工资", currency_code="CNY", orig_debit="10000.00", orig_credit="0"),
                    JournalLineIn(account_id=102, memo="计提社保", currency_code="CNY", orig_debit="2000.00", orig_credit="0"),
                    JournalLineIn(account_id=103, memo="应付工资", currency_code="CNY", orig_debit="0", orig_credit="10000.00"),
                    JournalLineIn(account_id=104, memo="应付社保", currency_code="CNY", orig_debit="0", orig_credit="2000.00"),
                ],
            ),
            actor,
            auto_post=True,
        )
        payment = ledger_service.create_journal_entry(
            db,
            JournalEntryCreateRequest(
                entity_id=1,
                entry_date=date(2026, 10, 26),
                entry_type="auto",
                description="发放10月工资",
                source_type="payroll_test",
                source_id="2",
                lines=[
                    JournalLineIn(account_id=103, memo="发工资", currency_code="CNY", orig_debit="10000.00", orig_credit="0"),
                    JournalLineIn(account_id=105, memo="银行出账", currency_code="CNY", orig_debit="0", orig_credit="10000.00"),
                ],
            ),
            actor,
            auto_post=True,
        )

        ov_before = payroll_assets.get_payroll_overview(db, entity_id=1)
        m_before = next(r for r in ov_before["monthly"] if r["period_ym"] == "2026-10")
        assert m_before["salary_accrued"] == "10000.00"
        assert m_before["social_unit_accrued"] == "2000.00"
        assert m_before["salary_paid"] == "10000.00"

        # Reverse both vouchers -> monthly payroll accrued & paid must net to 0.00
        ledger_service.reverse_journal_entry(
            db, entry_id=payment.id, reversal_date=date(2026, 10, 27), reason="误录发放冲销", actor=actor
        )
        ledger_service.reverse_journal_entry(
            db, entry_id=accrual.id, reversal_date=date(2026, 10, 27), reason="误录计提冲销", actor=actor
        )

        ov_after = payroll_assets.get_payroll_overview(db, entity_id=1)
        m_after = next(r for r in ov_after["monthly"] if r["period_ym"] == "2026-10")
        assert m_after["salary_accrued"] == "0.00"
        assert m_after["social_unit_accrued"] == "0.00"
        assert m_after["salary_paid"] == "0.00"
        assert ov_after["summary"]["balance_2211001"] == "0.00"
        assert ov_after["summary"]["balance_2211002"] == "0.00"
    finally:
        db.close()


def test_m2_closing_pnl_can_regenerate_after_reversal():
    db = _make_session()
    try:
        actor = _owner()
        db.add_all([
            User(id=1, username="owner1", display_name="Owner", password_hash="x"),
            Currency(code="CNY", name="人民币", symbol="¥", minor_unit=2, is_active=True),
            Entity(id=1, code="E1", name="测试主体", tax_id="91330100MA11111111", base_currency="CNY"),
            AccountingPeriod(id=1, entity_id=1, period_ym="2026-10", status="open"),
            Account(id=201, code="1002", name="银行存款", category="asset", normal_side="debit", is_active=True),
            Account(id=202, code="5001", name="主营业务收入", category="revenue", normal_side="credit", is_active=True),
            Account(id=203, code="3103", name="本年利润", category="equity", normal_side="credit", is_active=True),
        ])
        db.commit()

        ledger_service.create_journal_entry(
            db,
            JournalEntryCreateRequest(
                entity_id=1,
                entry_date=date(2026, 10, 10),
                entry_type="auto",
                description="确认收入",
                source_type="rev_test",
                source_id="1",
                lines=[
                    JournalLineIn(account_id=201, memo="收款", currency_code="CNY", orig_debit="500.00", orig_credit="0"),
                    JournalLineIn(account_id=202, memo="收入", currency_code="CNY", orig_debit="0", orig_credit="500.00"),
                ],
            ),
            actor,
            auto_post=True,
        )

        res1 = create_close_pnl_voucher(entity_id=1, period_ym="2026-10", actor=actor, db=db)
        je1 = db.get(JournalEntry, res1["journal_id"])
        assert je1 is not None and je1.status == "draft"

        # Post and then reverse the closing P&L voucher
        ledger_service.post_journal_entry_direct(db, je1.id, actor)
        ledger_service.reverse_journal_entry(
            db, entry_id=je1.id, reversal_date=date(2026, 10, 31), reason="补录凭证后重结损益", actor=actor
        )
        db.refresh(je1)
        assert je1.status == "reversed"

        # Regenerating closing P&L must create a NEW draft voucher instead of colliding or returning reversed je1
        res2 = create_close_pnl_voucher(entity_id=1, period_ym="2026-10", actor=actor, db=db)
        assert res2["journal_id"] != je1.id
        assert res2["status"] == "draft"
    finally:
        db.close()


def test_h2_h3_m21_draft_preview_binding_actor_ttl_tax_id_and_payee():
    db = _make_session()
    try:
        actor1 = _owner(1)
        actor2 = _owner(2)
        db.add_all([
            User(id=1, username="owner1", display_name="Owner1", password_hash="x"),
            User(id=2, username="owner2", display_name="Owner2", password_hash="x"),
            Entity(id=1, code="E1", name="浙江测试科技有限公司", tax_id="91330100MA11111111", base_currency="CNY"),
        ])
        db.commit()

        # 1. Entity without tax_id must fail closed
        no_tax_entity = SimpleNamespace(id=9, name="无税号公司", tax_id="")
        cfg = SimpleNamespace(
            lemonclaw_api_key="sk-test-1234",
            lemonclaw_invoice_eiscid="E1",
            lemonclaw_invoice_live_enabled=True,
            lemonclaw_launcher_path=__file__,
        )
        with patch.object(
            lemon_invoice,
            "_run_cli",
            side_effect=lambda args, **_kw: (
                {"status": "authenticated"}
                if "auth" in args
                else {"data": [{"companyName": "无税号公司", "eiscid": "E1"}]}
                if "account" in args
                else {"state": 1000, "data": {"companyName": "无税号公司", "uscic": "91330100MA11111111", "taxpayerType": 1, "eiscid": "E1"}}
            ),
        ):
            with pytest.raises(AppError) as no_tax_exc:
                lemon_invoice._ensure_invoice_context(cfg, no_tax_entity)
            assert no_tax_exc.value.code == "ENTITY_TAX_ID_REQUIRED"

        # 2. M-21: Payee, reviewer, receiver_name, and contract_no flow into payload
        seller = {
            "eiscid": "E1",
            "companyId": "C1",
            "name": "浙江测试科技有限公司",
            "uscic": "91330100MA11111111",
            "taxpayerType": 2,
        }
        req = {
            "entity_id": 1,
            "invoice_type": 0,
            "buyer_type": 2,
            "buyer_name": "测试购方有限公司",
            "buyer_tax_id": "91330100MA20000001",
            "contract_no": "HT-2026-88",
            "receiver_name": "张三",
            "payee": "李四",
            "reviewer": "王五",
            "issuer": "赵六",
            "lines": [
                {
                    "item_name": "*现代服务*咨询费",
                    "item_tax_classification_code": "3040201010000000000",
                    "item_tax_classification_short_name": "现代服务",
                    "tax_rate_type": 3,
                    "amount": "100.00",
                    "tax": "6.00",
                    "amount_include_tax": "106.00",
                }
            ],
        }
        inv_obj, _ = lemon_invoice.build_lemon_invoice_payload(seller, req)
        assert inv_obj["remark"]["receiver"] == "李四"
        assert inv_obj["remark"]["auditor"] == "王五"
        assert inv_obj["remark"]["info"] == "业务单号：HT-2026-88"
        assert inv_obj["recipient"]["name"] == "张三"

        entity = db.get(Entity, 1)
        with (
            patch.object(lemon_invoice, "_ensure_invoice_context", return_value=seller),
            patch.object(lemon_invoice, "_restore_acc_context_if_configured"),
            patch.object(lemon_invoice, "_resolve_api_key_last_four", return_value="1234"),
            patch.object(
                lemon_invoice,
                "_run_cli",
                side_effect=lambda args, **_kw: (
                    {"ok": True, "data": {"flowId": "F1"}}
                    if "invoice-immediate-flow" in args
                    else {"ok": True, "data": {"batchId": "B-DRAFT-1", "previewUrl": "https://example.test/p"}}
                    if "invoice-preview" in args
                    else {"ok": True, "state": 1000, "data": {"draftId": "D1"}}
                ),
            ),
        ):
            lemon_invoice.create_remote_preview(entity, req, actor1, db)

            # H-3: save_remote_draft rejects tampered payload after preview
            tampered = {**req, "payee": "篡改收款人", "batch_id": "B-DRAFT-1"}
            with pytest.raises(AppError) as draft_drift:
                lemon_invoice.save_remote_draft(entity, tampered, actor1, db)
            assert draft_drift.value.code == "PREVIEW_SNAPSHOT_MISMATCH"

            # H-3: save_remote_draft rejects different actor
            with pytest.raises(AppError) as wrong_actor:
                lemon_invoice.save_remote_draft(entity, {**req, "batch_id": "B-DRAFT-1"}, actor2, db)
            assert wrong_actor.value.code == "PREVIEW_ACTOR_MISMATCH"

            # H-3: Exact preview snapshot + same actor succeeds
            ok_draft = lemon_invoice.save_remote_draft(entity, {**req, "batch_id": "B-DRAFT-1"}, actor1, db)
            assert ok_draft["ok"] is True

            # H-3: Arbitrary confirmation_text rejected
            with pytest.raises(AppError) as bad_confirm:
                lemon_invoice.issue_formal_invoice(
                    entity, {**req, "batch_id": "B-DRAFT-1", "confirmation_text": "随便写点什么"}, actor1, db
                )
            assert bad_confirm.value.code == "CONFIRMATION_REQUIRED"

            # H-3: Expired preview rejected
            plog = db.query(AuditLog).filter(AuditLog.action == "lemon_invoice_preview").one()
            plog.created_at = datetime.now(timezone.utc) - timedelta(hours=3)
            db.commit()
            with pytest.raises(AppError) as expired_exc:
                lemon_invoice.save_remote_draft(entity, {**req, "batch_id": "B-DRAFT-1"}, actor1, db)
            assert expired_exc.value.code == "PREVIEW_EXPIRED"
    finally:
        db.close()


def test_h4_and_h9_treasury_tax_recompute_red_guard_and_void_reimport():
    db = _make_session()
    try:
        actor = _owner()
        ent = Entity(id=1, code="E1", name="浙江测试科技有限公司", tax_id="91330100MA11111111", base_currency="CNY")
        db.add_all([
            User(id=1, username="owner1", display_name="Owner", password_hash="x"),
            Currency(code="CNY", name="人民币", symbol="¥", minor_unit=2, is_active=True),
            ent,
            AccountingPeriod(id=1, entity_id=1, period_ym="2026-10", status="open"),
        ])
        db.commit()

        # Explicit exempt/non-taxable/zero_rate line must have 0 tax
        with pytest.raises(AppError) as zt_exc:
            treasury_service.create_invoice(
                db,
                direction="input",
                payload=InvoiceCreateRequest(
                    entity_id=1,
                    invoice_no="263300000901",
                    issue_date=date(2026, 10, 15),
                    counterparty_name="测试供应商",
                    lines=[InvoiceLineIn(item_name="免税服务", amount_excl_tax="100.00", tax_rate="0", tax_treatment="exempt", tax_amount="6.00")],
                ),
                actor=actor,
            )
        assert zt_exc.value.code == "ZERO_TAX_MUST_BE_ZERO"

        # Per PATCH-02-INVOICE-IMPORT.md, unlinked red invoice is allowed (flagged for review in close readiness)
        unlinked_red = treasury_service.create_invoice(
            db,
            direction="input",
            payload=InvoiceCreateRequest(
                entity_id=1,
                invoice_no="263300000902",
                is_red=True,
                issue_date=date(2026, 10, 15),
                counterparty_name="测试供应商",
                lines=[InvoiceLineIn(item_name="服务", amount_excl_tax="-100.00", tax_rate="0.06", tax_amount="-6.00")],
            ),
            actor=actor,
        )
        assert unlinked_red.is_red is True and unlinked_red.original_invoice_id is None

        # Register normal blue invoice
        blue = treasury_service.create_invoice(
            db,
            direction="input",
            payload=InvoiceCreateRequest(
                entity_id=1,
                invoice_no="263300000903",
                invoice_code="",
                issue_date=date(2026, 10, 15),
                counterparty_name="测试供应商",
                lines=[InvoiceLineIn(item_name="服务", amount_excl_tax="100.00", tax_rate="0.06", tax_amount="6.00")],
            ),
            actor=actor,
        )
        assert blue.tax_status == "pending"

        # H-9 (workbook classify): Re-importing the same invoice with is_void=True MUST flag conflict (no silent overwrite, no false duplicate)
        parsed_void = {
            "errors": [],
            "invoices": [
                {
                    "row": 2,
                    "invoice_no": "263300000903",
                    "invoice_code": "",
                    "invoice_type": "数电普通发票",
                    "issue_date": "2026-10-15",
                    "counterparty_name": "测试供应商",
                    "is_red": False,
                    "is_void": True,
                    "original_invoice_no": None,
                    "net": "100.00",
                    "tax": "6.00",
                    "gross": "106.00",
                    "remark": "",
                    "lines": [
                        {
                            "item_name": "服务",
                            "tax_rate": "0.06",
                            "amount_excl_tax": "100.00",
                            "tax_amount": "6.00",
                            "spec": None,
                            "unit": None,
                            "quantity": None,
                            "unit_price": None,
                        }
                    ],
                }
            ],
        }
        recs, errs = invoice_import.classify(db, 1, "input", parsed_void)
        assert recs[0]["status"] == "conflict"
        assert any("已作废" in e for e in errs)

        # H-9 (cloud sync): Cloud void status on a pending local invoice classifies as mismatch (no silent overwrite)
        cloud_classified = cloud_invoice_import.classify_raw_invoices(
            db,
            ent,
            "input",
            58,
            [{"发票号码": "263300000903", "发票状态": "已作废", "开票日期": "2026-10-15", "供应商名称": "测试供应商", "价税合计": "106.00"}],
            [],
        )
        item = cloud_classified["items"][0]
        assert item["classification"] == "mismatch"
        assert "已作废" in item["reason"]
        db.refresh(blue)
        assert blue.tax_status == "pending"

        # Once local is manually marked void, cloud void matches as duplicate
        blue.tax_status = "void"
        db.commit()
        cloud_classified2 = cloud_invoice_import.classify_raw_invoices(
            db,
            ent,
            "input",
            58,
            [{"发票号码": "263300000903", "发票状态": "已作废", "开票日期": "2026-10-15", "供应商名称": "测试供应商", "价税合计": "106.00"}],
            [],
        )
        assert cloud_classified2["items"][0]["classification"] == "duplicate"
    finally:
        db.close()
