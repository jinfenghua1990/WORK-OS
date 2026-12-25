from decimal import Decimal
from unittest.mock import MagicMock

from app.modules.ledger.monthly_bookkeeper import (
    _classify_input_invoice,
    _is_deductible_invoice,
    _load_prior_recurring_templates,
)


def test_classify_exhibition_direct_costs_to_5401():
    res1 = _classify_input_invoice(["*会展服务*展台搭建费"], "电子发票(增值税专用发票)", bl_name="会务项目")
    assert res1["account"] == "5401" and res1["matched_rule"] is True

    res2 = _classify_input_invoice(["*文化体育服务*演出费"], "电子发票(普通发票)", bl_name="会务项目", counterparty="恩施机器人表演工作室")
    assert res2["account"] == "5401" and res2["matched_rule"] is True

    res3 = _classify_input_invoice(["*旅游服务*代订住宿及地接"], "电子发票(普通发票)", bl_name="会务项目", counterparty="恩施旅行社")
    assert res3["account"] == "5401" and res3["matched_rule"] is True


def test_classify_wms_api_and_express_and_ticket_refund():
    wms = _classify_input_invoice(["*生产生活服务*吉客云WMSAPI"], "电子发票(普通发票)", bl_name="咖啡项目")
    assert wms["account"] == "5602019" and wms["matched_rule"] is True

    sf = _classify_input_invoice(["*物流辅助服务*收派服务费"], "电子发票(增值税专用发票)", bl_name="咖啡项目")
    assert sf["account"] == "5401" and sf["matched_rule"] is True

    refund = _classify_input_invoice(["*运输服务*退票费"], "电子发票(铁路电子客票)", bl_name="会务项目")
    assert refund["account"] == "5602006" and refund["matched_rule"] is True


def test_is_deductible_invoice_recognizes_special_and_passenger_etickets():
    assert _is_deductible_invoice("电子发票(增值税专用发票)") == (True, False)
    assert _is_deductible_invoice("电子发票(铁路电子客票)") == (False, True)
    assert _is_deductible_invoice("电子发票(航空运输电子客票行程单)") == (False, True)
    assert _is_deductible_invoice("电子发票(普通发票)") == (False, False)


def test_prior_recurring_templates_prefers_native_posted_journal_entries():
    db = MagicMock()
    first_res = MagicMock()
    first_res.scalar.return_value = "2026-09"

    second_res = MagicMock()
    second_res.mappings.return_value.all.return_value = [
        {"id": 101, "description": "计提工资", "code": "5602001", "base_debit": Decimal("5000.00"), "base_credit": Decimal("0.00"), "memo": "计提工资"},
        {"id": 101, "description": "计提工资", "code": "2211001", "base_debit": Decimal("0.00"), "base_credit": Decimal("5000.00"), "memo": "计提工资"},
        {"id": 102, "description": "发放工资", "code": "2211001", "base_debit": Decimal("5000.00"), "base_credit": Decimal("0.00"), "memo": "发放工资"},
        {"id": 102, "description": "发放工资", "code": "1221005", "base_debit": Decimal("0.00"), "base_credit": Decimal("500.00"), "memo": "发放工资"},
        {"id": 102, "description": "发放工资", "code": "1002001", "base_debit": Decimal("0.00"), "base_credit": Decimal("4500.00"), "memo": "发放工资"},
        {"id": 103, "description": "计提社保", "code": "5602002", "base_debit": Decimal("1185.27"), "base_credit": Decimal("0.00"), "memo": "计提社保"},
        {"id": 103, "description": "计提社保", "code": "2211002", "base_debit": Decimal("0.00"), "base_credit": Decimal("1185.27"), "memo": "计提社保"},
        {"id": 104, "description": "缴纳社保", "code": "2211002", "base_debit": Decimal("1185.27"), "base_credit": Decimal("0.00"), "memo": "缴纳社保"},
        {"id": 104, "description": "缴纳社保", "code": "1221005", "base_debit": Decimal("500.00"), "base_credit": Decimal("0.00"), "memo": "缴纳社保"},
        {"id": 104, "description": "缴纳社保", "code": "1002001", "base_debit": Decimal("0.00"), "base_credit": Decimal("1685.27"), "memo": "缴纳社保"},
    ]
    # 5th keyword (depreciation) triggers fallback check on historical_vouchers
    third_res = MagicMock()
    third_res.scalar.return_value = None

    db.execute.side_effect = [first_res, second_res, third_res]

    tpl = _load_prior_recurring_templates(db, entity_id=1, period_ym="2026-10")
    assert tpl["source_period"] == "2026-09"
    assert tpl["source_kind"] == "posted_ledger"
    assert set(tpl["vouchers"].keys()) == {"payroll_accrue", "payroll_pay", "social_accrue", "social_pay"}
    assert tpl["social_pay_total"] == Decimal("1685.27")
    assert tpl["social_pay_unit"] == Decimal("1185.27")
    assert tpl["social_pay_personal"] == Decimal("500.00")
