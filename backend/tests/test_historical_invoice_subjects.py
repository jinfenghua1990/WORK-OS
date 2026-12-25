from types import SimpleNamespace

from app.modules.ledger.historical_invoice_categories import amount_candidates, subject_candidates


def test_candidates_require_referenced_subjects():
    subjects = [{"code": "1405", "name": "库存商品"}, {"code": "2202", "name": "应付账款"}]
    assert subject_candidates("采购支出", subjects) == subjects[:1]
    assert subject_candidates("采购支出", []) == []
    assert subject_candidates("未知类型", subjects) == []


def test_amount_candidates_require_period_and_exclude_closing():
    voucher = SimpleNamespace(id=1, period_ym="2026-05", voucher_no="记-1", lines=[
        {"subject_code": "1405", "subject_name": "库存商品", "debit": "100", "credit": "0", "memo": "采购"},
        {"subject_code": "1405", "debit": "100", "credit": "0", "memo": "结转损益"},
    ])
    assert len(amount_candidates("采购支出", "2026-05", ["100"], [voucher])) == 1
    assert amount_candidates("采购支出", "2026-04", ["100"], [voucher]) == []
    assert amount_candidates("采购支出", "2026-05", ["99"], [voucher]) == []
def test_invoice_line_review_preserves_amounts_and_rates():
    from decimal import Decimal as D
    from types import SimpleNamespace as N
    from app.modules.ledger.historical_invoice_categories import invoice_line_review
    inv = N(id=1, invoice_no="123", amount_excl_tax=D("150"), tax_amount=D("8"), total_amount=D("158"))
    lines = [N(line_no=1, item_name="商品", tax_rate=D(".13"), amount_excl_tax=D("50"),
               tax_amount=D("6.5"), total_amount=D("56.5")),
             N(line_no=2, item_name="服务", tax_rate=D(".015"), amount_excl_tax=D("100"),
               tax_amount=D("1.5"), total_amount=D("101.5"))]
    result = invoice_line_review(inv, lines)
    assert result["totals_match"] and result["multiple_rates"] and result["line_count"] == 2
    assert not invoice_line_review(inv, lines[:1])["totals_match"]
    assert not invoice_line_review(inv, [])["totals_match"]


def test_target_proposals_do_not_invent_business_links():
    from app.modules.ledger.historical_invoice_categories import invoice_target_proposal
    target = {"id": 1, "business_line_id": 2, "kind": "expense", "name": "福利费"}
    row = {"category": "福利费", "business_line_ids": [2], "business_line_codes": ["shared"]}
    result = invoice_target_proposal(row, [target])
    assert result["proposal_status"] == "公共费用待细分"
    assert result["target_candidates"] == []
    row["business_line_codes"] = ["meeting"]
    assert invoice_target_proposal(row, [target])["target_candidates"] == [target]
    row["business_line_ids"] = [3]
    assert invoice_target_proposal(row, [target])["target_candidates"] == []
    row.update(business_line_codes=["coffee"], direction="output",
               coffee_links=[{"status": "active"}])
    assert invoice_target_proposal(row, [target])["proposal_status"] == "咖啡销售单待核"
    row["direction"] = "input"
    assert invoice_target_proposal(row, [target])["proposal_status"] == "咖啡已有单据关联"


def test_invoice_order_reference_requires_exact_identifier_and_preserves_duplicates():
    from types import SimpleNamespace as N
    from app.modules.ledger.historical_invoice_categories import invoice_source_reference_review
    orders = [N(id=1,order_no="SO123",source_key="A",raw_31_json={"网店订单号":"123"}),
              N(id=2,order_no="SO124",source_key="B",raw_31_json={"网店订单号":"123"})]
    invoices = [N(id=9,invoice_no="INV",direction="output",source_order_refs=["123","SO123","12"])]
    rows = invoice_source_reference_review(invoices, orders, [])
    assert [r["status"] for r in rows] == ["多个候选","唯一候选","本地未找到"]
    assert rows[0]["candidate_ids"] == [1,2]
