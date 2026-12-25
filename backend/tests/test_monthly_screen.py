from app.modules.ledger.monthly_bookkeeper import screen_drafts


def test_group_held_without_losing_complete_voucher():
    good = dict(source_invoice_ids=[1], source_bank_ids=[], rule_key="input")
    group = dict(good, source_invoice_ids=[1, 2])
    ready, pending = screen_drafts([group, good], {1:[{"business_line_id":1}],2:[{}]}, {1:["服务"]}, [])
    assert ready == [good] and len(pending) == 2


def test_unverified_payment_and_prior_template_held():
    v = dict(source_invoice_ids=[], source_bank_ids=[1], rule_key="bank_outflow", lines=[{"code":"test"}])
    t = dict(v, source_bank_ids=[], rule_key="payroll_pay", description="工资")
    ready, pending = screen_drafts([v,t], {}, {}, [{"id":1,"bank_code":"test","business_line_id":1}])
    assert not ready and len(pending) == 2



def test_ambiguous_payment_and_missing_bank_are_reported():
    b = dict(id=1, direction="out", amount="10", counterparty_raw="A", business_line_id=1, bank_code="bank")
    v = dict(source_invoice_ids=[1],source_bank_ids=[1],rule_key="input_manual_account",lines=[{"code":"bank"}])
    inv = dict(direction="input", counterparty_name="A", total_amount="10",business_line_id=1)
    assert screen_drafts([v],{1:[inv]},{1:["服务"]},[b]) == ([v], [])
    ready, pending = screen_drafts([v],{1:[inv],2:[inv]},{1:["服务"]},[b,dict(b,id=2)])
    assert not ready and len(pending)==2


def test_meeting_transport_needs_project_and_explicit_account():
    v = dict(source_invoice_ids=[1],source_bank_ids=[],rule_key="input_transport")
    ready,pending=screen_drafts([v],{1:[dict(business_line_id=1)]},{1:["票价"]},[],{1:"会务项目"})
    assert not ready and len(pending)==2


def test_missing_month_sources():
    from app.modules.ledger.monthly_bookkeeper import missing_sources
    assert len(missing_sources(dict(purchases=0, sales=0, bank=0))) == 3
    assert not missing_sources(dict(purchases=2, sales=1, bank=1))


def test_incomplete_invoice_excluded_before_grouping():
    from app.modules.ledger.monthly_bookkeeper import invoice_ready
    warnings = []
    inv = dict(id=1, direction="output")
    assert invoice_ready(inv, [dict(business_line_id=1)], {1:["咖啡"]}, {}, warnings)
    assert not invoice_ready(dict(inv,id=2), [{}], {}, {}, warnings)
    assert len(warnings)==2


def test_review_gate():
    import pytest
    from app.core.errors import AppError
    from app.modules.ledger.monthly_bookkeeper import review_version, require_ready
    p = dict(vouchers=[{"amount":"10"}], issues=[])
    require_ready(p, review_version(p), [])
    p["issues"] = [dict(key="source_bank", severity="confirm", title="银行")]
    with pytest.raises(AppError, match=".*"):
        require_ready(p, review_version(p), [])
    version = review_version(p)
    require_ready(p, version, ["source_bank"])
    p["vouchers"][0]["amount"]="12"
    with pytest.raises(AppError) as err:
        require_ready(p, version, ["source_bank"])
    assert err.value.code=="STALE_PREVIEW"
    p["issues"][0]["severity"]="blocker"
    with pytest.raises(AppError) as err:
        require_ready(p, review_version(p), ["source_bank"])
    assert err.value.code=="MISSING_DOCUMENTS"


def test_refunds_reverse_income_without_netting_projects():
    from app.modules.ledger.monthly_bookkeeper import _closing_lines
    lines = _closing_lines("2026-10", {("5001", 1, 2): -90, ("5001", 1, 3): 90}, revenue=True)
    assert [(r["code"], r["project_id"], r["debit"], r["credit"]) for r in lines] == [
        ("5001", 2, 0, 90), ("5001", 3, 90, 0), ("3103", 2, 90, 0), ("3103", 3, 0, 90)]


def test_zero_net_expense_closes_both_accounts_without_zero_profit_line():
    from app.modules.ledger.monthly_bookkeeper import _closing_lines
    lines = _closing_lines("2026-10", {("5601", 1, None): 20, ("5602", 1, None): -20}, revenue=False)
    assert [(r["code"], r["debit"], r["credit"]) for r in lines] == [
        ("5601", 0, 20), ("5602", 20, 0)]
