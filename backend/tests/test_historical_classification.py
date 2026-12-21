from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.core.errors import AppError
from app.modules.ledger.historical_classification import classify_line, summarize, classify_workflow, workflow_summary
from app.modules.ledger.historical_invoice_categories import parse_snapshot


def test_source_subjects_and_unknowns():
    assert classify_line({"subject_code": "5602001", "subject_name": "管理费用-福利费"}) == ("费用", "管理费用-福利费")
    assert classify_line({"subject_code": "9999", "subject_name": "未知"}) == ("待分类", "未知")


def test_workflow_separates_closing_from_operating_lines():
    assert classify_workflow({"subject_code":"5001", "memo":"5月 结转损益"}) == "期末损益结转"
    assert classify_workflow({"subject_code":"5001", "memo":"销售商品"}) == "收入核算"
    assert classify_workflow({"subject_code":"5401", "memo":"结转销售成本"}) == "销售成本结转"
    assert classify_workflow({"subject_code":"9999"}) == "待人工分类"
    result = workflow_summary([SimpleNamespace(id=1, lines=[{"subject_code":"5001", "credit":"12.34"}])])
    assert result[0]["credit"] == "12.34" and result[0]["lines"] == 1


def test_summary_preserves_signed_amounts_and_distinct_vouchers():
    voucher = SimpleNamespace(id=1, lines=[
        {"subject_code": "5602", "subject_name": "管理费用", "debit": "100.01"},
        {"subject_code": "5602", "subject_name": "管理费用", "debit": "-20.01"},
    ])
    result = summarize([voucher])
    assert result["vouchers"] == 1 and result["lines"] == 2
    assert Decimal(result["categories"][0]["debit"]) == Decimal("80")
    assert result["categories"][0]["vouchers"] == 1


def test_snapshot_validates_entity_and_duplicate_numbers():
    raw = b'{"account":"A","directions":{"input":[],"output":[]}}'
    with pytest.raises(AppError):
        parse_snapshot(raw, "B")
    with pytest.raises(AppError):
        parse_snapshot(raw, "A")


def test_cloud_link_only_attributes_balanced_single_invoice():
    from app.modules.ledger.historical_classification import link_cloud_invoice_vouchers
    number = "12345678901234567890"
    voucher = SimpleNamespace(id=1, voucher_no="记-1", period_ym="2026-09",
        source_header={"凭证ID":"9", "期间ID":"8"}, lines=[
            {"memo":number, "subject_code":"6602", "debit":"100", "credit":"0"},
            {"memo":number, "subject_code":"1002", "debit":"0", "credit":"100"}])
    header = {"发票号码":number, "pid":"8", "vid":"9", "价税合计":"100"}
    assert len(link_cloud_invoice_vouchers([header], [voucher])[0]["attribution"]["attributed_lines"]) == 2
    header["价税合计"] = "80"
    assert not link_cloud_invoice_vouchers([header], [voucher])[0]["attribution"]["attributed_lines"]
    voucher.lines = [{**line, 'memo':'费用报销'} for line in voucher.lines]
    header['价税合计'] = '100'
    assert len(link_cloud_invoice_vouchers([header], [voucher])[0]['attribution']['attributed_lines']) == 2
    other = {**header, '发票号码':'12345678901234567891'}
    assert not link_cloud_invoice_vouchers([header, other], [voucher])[0]['attribution']['attributed_lines']


def test_grouped_cloud_amount_candidates_remain_unconfirmed_and_unique():
    from app.modules.ledger.historical_classification import link_cloud_invoice_vouchers
    voucher = SimpleNamespace(id=1, voucher_no='记-1', period_ym='2026-09',
        source_header={'凭证ID':'9','期间ID':'8'}, lines=[
            {'subject_code':'6602','debit':'100','credit':'0','memo':'费用'},
            {'subject_code':'1405','debit':'200','credit':'0','memo':'采购'},
            {'subject_code':'2202','debit':'0','credit':'300','memo':'应付'}])
    headers = [{'发票号码':'12345678','pid':8,'vid':9,'direction':'input','合计金额':'100','价税合计':'100'},
               {'发票号码':'12345679','pid':8,'vid':9,'direction':'input','合计金额':'200','价税合计':'200'}]
    rows = link_cloud_invoice_vouchers(headers, [voucher])
    assert not rows[0]['attribution']['attributed_lines']
    assert rows[0]['subject_candidates'][0]['subject_code'] == '6602'
    headers.append({**headers[0], '发票号码':'12345680'})
    assert not link_cloud_invoice_vouchers(headers, [voucher])[0]['subject_candidates']


def test_grouped_gross_amount_is_candidate_only_and_rejects_opposite_sign():
    from app.modules.ledger.historical_classification import link_cloud_invoice_vouchers
    voucher = SimpleNamespace(id=1, voucher_no='记-1', period_ym='2026-09',
        source_header={'凭证ID':'9','期间ID':'8'}, lines=[
            {'subject_code':'5602','debit':'106','credit':'0','memo':'费用'},
            {'subject_code':'1405','debit':'200','credit':'0','memo':'采购'},
            {'subject_code':'2202','debit':'0','credit':'306','memo':'应付'}])
    header = {'发票号码':'12345678','pid':8,'vid':9,'direction':'input','合计金额':'100','价税合计':'106'}
    row = link_cloud_invoice_vouchers([header], [voucher])[0]
    assert row['subject_candidates'][0]['subject_code'] == '5602'
    assert not row['attribution']['attributed_lines']
    header.update({'合计金额':'-100','价税合计':'-106'})
    assert not link_cloud_invoice_vouchers([header], [voucher])[0]['subject_candidates']
