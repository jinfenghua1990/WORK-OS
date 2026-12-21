from app.modules.ledger.historical_invoice_categories import invoice_voucher_subjects

def test_grouped_voucher_keeps_only_explicit_lines():
    lines=[{"memo":"12345678","subject_code":"5602016","debit":"100"},
           {"memo":"87654321","subject_code":"5602006","debit":"200"},
           {"memo":"付款","subject_code":"1002","credit":"300"}]
    assert invoice_voucher_subjects(lines,"12345678",100)["attributed_lines"]==lines[:1]

def test_shared_line_requires_review():
    lines=[{"memo":"12345678 / 87654321","debit":"300"},
           {"memo":"付款","credit":"300"}]
    assert invoice_voucher_subjects(lines,"12345678",100)["attributed_lines"]==[]


def test_single_invoice_includes_tax_and_settlement():
    lines=[{"memo":"12345678","subject_code":"5602016","debit":"90"},
           {"memo":"tax","subject_code":"222100101","debit":"10"},
           {"memo":"payable","subject_code":"2202","credit":"100"}]
    assert invoice_voucher_subjects(lines,"12345678",100)["attributed_lines"]==lines

def test_amount_mismatch_does_not_assign_counterpart():
    lines=[{"memo":"12345678","subject_code":"5602016","debit":"90"},
           {"memo":"payable","subject_code":"2202","credit":"90"}]
    assert len(invoice_voucher_subjects(lines,"12345678",100)["attributed_lines"])==1


def test_short_number_requires_invoice_label():
    from app.modules.ledger.historical_classification import register_invoice_numbers
    assert register_invoice_numbers("发票号：088431", {"088431"}) == {"088431"}
    assert register_invoice_numbers("订单 088431", {"088431"}) == set()
    assert register_invoice_numbers("发票号08843199", {"088431"}) == set()


def test_register_account_validation():
    from types import SimpleNamespace
    from app.modules.ledger.historical_classification import validate_register_subjects
    row={"subjects":["5602016","999","1002"],"references":[{"attributed_lines":[
        {"subject_code":"5602016","subject_name":"福利费"}]}]}
    accounts={"5602016":SimpleNamespace(id=1,category="expense",normal_side="debit",requires_party=False,requires_project=False,name="管理费用-福利费",is_active=True),
              "1002":SimpleNamespace(id=1,category="expense",normal_side="debit",requires_party=False,requires_project=False,name="银行存款",is_active=False)}
    checks=validate_register_subjects([row],accounts)[0]["account_checks"]
    assert [x["status"] for x in checks]==["编码名称一致","科目缺失","科目已停用"]


def test_amount_party_candidates_do_not_match_amount_alone():
    from types import SimpleNamespace as N
    from datetime import date
    from decimal import Decimal
    from app.modules.ledger.historical_classification import invoice_amount_party_index, invoice_amount_party_candidates
    voucher=N(id=1,voucher_no="1",period_ym="2026-05",lines=[
        {"debit":"100","memo":"Example Ltd office","subject_code":"5602","subject_name":"expense"}])
    inv=N(counterparty_name="Example Ltd",total_amount=Decimal(100),
          amount_excl_tax=Decimal(100),issue_date=date(2026,5,1))
    idx=invoice_amount_party_index([voucher])
    assert len(invoice_amount_party_candidates(inv,idx))==1
    inv.counterparty_name="Other Ltd"
    assert invoice_amount_party_candidates(inv,idx)==[]


def test_cloud_voucher_id_scoped_to_period():
    from types import SimpleNamespace as N
    from app.modules.ledger.historical_classification import link_cloud_invoice_vouchers
    vouchers=[N(id=1,source_header={"凭证ID":"10","期间ID":"20"},voucher_no="1",
                period_ym="2026-09",lines=[])]
    headers=[{"发票号码":"123","vid":"10","pId":"20"},
             {"发票号码":"456","vid":"10","pId":"21"}]
    result=link_cloud_invoice_vouchers(headers,vouchers)
    assert len(result[0]["vouchers"])==1
    assert result[1]["vouchers"]==[]
