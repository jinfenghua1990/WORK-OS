"""Isolated regression tests for Batch 3: H-9 (void invoice import), M-11 (bank dedup & closed period)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
import io

import openpyxl
import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.core.errors import AppError
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import AuditLog, Currency, Entity
from app.modules.ledger.models import AccountingPeriod
from app.modules.treasury import invoice_workbook, service as treasury_service
from app.modules.treasury.models import Invoice, InvoiceLine
from app.modules.treasury.schemas import InvoiceCreateRequest, InvoiceLineIn


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type, _compiler, **_kw):
    return "INTEGER"


def _make_session():
    engine = create_engine("sqlite:///:memory:")
    for tbl in (
        Entity.__table__,
        Currency.__table__,
        AuditLog.__table__,
        AccountingPeriod.__table__,
        Invoice.__table__,
        InvoiceLine.__table__,
    ):
        tbl.create(bind=engine, checkfirst=True)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)()


def _actor() -> CurrentUser:
    return CurrentUser(
        id=1,
        username="clerk",
        display_name="Clerk",
        email="clerk@test.local",
        roles={"finance_clerk"},
        ip_address="127.0.0.1",
    )


def _build_tax_workbook_bytes(inv_status: str) -> bytes:
    wb = openpyxl.Workbook()
    ws_base = wb.active
    ws_base.title = "发票基础信息"
    ws_base.append([
        "序号", "发票代码", "数电发票号码", "销方识别号", "销方名称",
        "购方识别号", "购买方名称", "开票日期", "金额", "税额",
        "价税合计", "发票票种", "发票状态", "是否正数发票", "备注",
    ])
    ws_base.append([
        1, "", "26332000000100000001", "91330100MA20000001", "测试供应商有限公司",
        "91330100MA11111111", "浙江测试科技有限公司", "2026-10-15", "100.00", "6.00",
        "106.00", "数电普通发票", inv_status, "是", "",
    ])
    ws_detail = wb.create_sheet("信息汇总表")
    ws_detail.append([
        "发票代码", "数电发票号码", "货物或应税劳务名称", "规格型号", "单位",
        "数量", "单价", "金额", "税率", "税额", "价税合计",
    ])
    ws_detail.append([
        "", "26332000000100000001", "*现代服务*技术服务费", "", "次",
        "1", "100.00", "100.00", "6%", "6.00", "106.00",
    ])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_h9_workbook_preserves_void_status_flag():
    void_bytes = _build_tax_workbook_bytes("已作废")
    parsed_void = invoice_workbook.parse_workbook(
        void_bytes, "input", "浙江测试科技有限公司", "91330100MA11111111"
    )
    assert parsed_void["errors"] == []
    assert len(parsed_void["invoices"]) == 1
    assert parsed_void["invoices"][0]["is_void"] is True

    normal_bytes = _build_tax_workbook_bytes("正常")
    parsed_normal = invoice_workbook.parse_workbook(
        normal_bytes, "input", "浙江测试科技有限公司", "91330100MA11111111"
    )
    assert parsed_normal["errors"] == []
    assert parsed_normal["invoices"][0]["is_void"] is False


def test_m11_bank_fallback_source_key_is_stable_across_batches():
    norm = {
        "biz_date": "2026-10-15",
        "direction": "out",
        "amount": "250.00",
        "currency_code": "CNY",
        "account_ref": "1394",
        "counterparty": "测试供应商",
        "summary": "货款",
        "balance": "10000.00",
    }
    key_batch_1 = treasury_service._resolve_bank_import_source_key(None, norm, {}, batch_id=101, row_number=3)
    key_batch_2 = treasury_service._resolve_bank_import_source_key(None, norm, {}, batch_id=202, row_number=17)
    assert key_batch_1.startswith("auto:")
    assert key_batch_1 == key_batch_2

    # Different transaction produces a different key
    norm_diff = {**norm, "amount": "251.00"}
    assert treasury_service._resolve_bank_import_source_key(None, norm_diff, {}, batch_id=202, row_number=17) != key_batch_1

    # Explicit source_key still wins
    assert treasury_service._resolve_bank_import_source_key("BANK-TX-999", norm, {}, batch_id=1, row_number=1) == "BANK-TX-999"


def test_m11_create_invoice_blocks_closed_period_for_manual_entry():
    db = _make_session()
    try:
        db.add_all([
            Entity(id=1, code="E1", name="浙江测试科技有限公司", base_currency="CNY"),
            Currency(code="CNY", name="人民币", symbol="¥", minor_unit=2, is_active=True),
            AccountingPeriod(id=1, entity_id=1, period_ym="2026-09", status="closed"),
            AccountingPeriod(id=2, entity_id=1, period_ym="2026-10", status="open"),
        ])
        db.commit()

        payload_closed = InvoiceCreateRequest(
            entity_id=1,
            invoice_no="263300000001",
            issue_date=date(2026, 9, 20),
            counterparty_name="测试供应商",
            currency_code="CNY",
            exchange_rate="1",
            lines=[
                InvoiceLineIn(
                    item_name="测试服务",
                    amount_excl_tax="100.00",
                    tax_rate="0.06",
                    tax_amount="6.00",
                )
            ],
        )
        with pytest.raises(AppError) as exc_info:
            treasury_service.create_invoice(db, direction="input", payload=payload_closed, actor=_actor())
        assert exc_info.value.code == "PERIOD_CLOSED"
        assert exc_info.value.status_code == 409

        # Open period succeeds
        payload_open = payload_closed.model_copy(update={"invoice_no": "263300000002", "issue_date": date(2026, 10, 15)})
        inv = treasury_service.create_invoice(db, direction="input", payload=payload_open, actor=_actor())
        assert inv.invoice_no == "263300000002"
        assert inv.tax_status == "pending"
    finally:
        db.close()
