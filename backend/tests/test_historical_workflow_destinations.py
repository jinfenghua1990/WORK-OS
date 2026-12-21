from types import SimpleNamespace

from app.modules.ledger.historical_classification import asset_payroll_balances, tax_period_coverage, workflow_destinations


def test_business_attribution_keeps_direct_and_context_evidence_separate():
    from app.modules.ledger.historical_classification import business_attribution_review
    voucher = SimpleNamespace(id=1,period_ym="2026-05",voucher_no="记-1",lines=[
        {"subject_code":"5602","memo":"报销 12345678"},
        {"subject_code":"1002","memo":"银行付款"},
        {"subject_code":"5602","memo":"另票 87654321"}])
    invoices = [{"invoice_id":1,"number":"12345678","allocation":"完整","businesses":["会务项目"]},
                {"invoice_id":2,"number":"87654321","allocation":"金额不完整","businesses":["咖啡项目"]}]
    rows = business_attribution_review([voucher], invoices)
    assert rows[0]["status"] == "直接引用单一业务"
    assert rows[1]["status"] == "仅凭证内有发票引用"
    assert rows[1]["business_candidates"] == []
    assert rows[2]["status"] == "引用发票分配待核"
    assert not any(r["posting_allowed"] for r in rows)


def test_workflow_destinations_preserve_evidence_and_separate_closing():
    vouchers = [
        SimpleNamespace(id=1, lines=[
            {"subject_code": "5602016", "memo": "福利费", "debit": "100", "credit": "0"},
            {"subject_code": "1002", "memo": "银行付款", "debit": "0", "credit": "100"},
        ]),
        SimpleNamespace(id=2, lines=[
            {"subject_code": "5602016", "memo": "结转损益", "debit": "0", "credit": "100"},
        ]),
    ]
    rows = {r["category"]: r for r in workflow_destinations(vouchers)}
    assert rows["费用核算"]["destination"] == "进项与费用分配"
    assert rows["资金收付"]["path"] == "/treasury/bank"
    assert rows["期末损益结转"]["credit"] == "100"
    assert rows["费用核算"]["vouchers"] == 1
    assert all(r["evidence_needed"] for r in rows.values())


def test_unknown_subject_requires_review():
    rows = workflow_destinations([SimpleNamespace(id=1, lines=[
        {"subject_code": "999999", "debit": "1", "credit": "0"}
    ])])
    assert rows[0]["category"] == "待人工分类"
    assert rows[0]["destination"] == "凭证复核"


def test_tax_coverage_does_not_infer_reconciliation_from_vouchers():
    vouchers = [SimpleNamespace(id=1, period_ym="2026-05", lines=[
        {"subject_code": "2221001", "subject_name": "应交税费", "debit": "12", "credit": "0"},
        {"subject_code": "1002", "debit": "0", "credit": "12"},
    ])]
    rows = tax_period_coverage(vouchers, [])
    assert rows[0]["tax_lines"] == 1
    assert rows[0]["reconciliation_statuses"] == []
    rows = tax_period_coverage(vouchers, [SimpleNamespace(period_ym="2026-05", status="draft")])
    assert rows[0]["reconciliation_statuses"] == ["draft"]


def test_asset_payroll_preserves_source_balances_without_summing_subaccounts():
    period = SimpleNamespace(period_ym="2026-05", rows=[
        {"科目编码": "1601", "科目名称": "固定资产", "期末余额-借方": "100"},
        {"科目编码": "160101", "科目名称": "固定资产明细", "期末余额-借方": "100"},
        {"科目编码": "2211", "科目名称": "应付职工薪酬", "期末余额-贷方": "20"},
        {"科目编码": "1002", "科目名称": "银行存款"},
    ])
    rows = asset_payroll_balances([period])
    assert len(rows) == 3
    assert sum(r["category"] == "资产" for r in rows) == 2
    assert next(r for r in rows if r["code"] == "2211")["期末余额-贷方"] == "20"
def test_invoice_numbers_in_memo_respects_numeric_boundaries():
    from app.modules.ledger.historical_classification import invoice_numbers_in_memo
    assert invoice_numbers_in_memo("发票25462000000006276652，另票24327200000226274118") == {
        "25462000000006276652", "24327200000226274118"
    }
    assert invoice_numbers_in_memo("123456789012345678901234567890123") == set()
    assert invoice_numbers_in_memo(None) == set()


def test_bank_candidates_require_matching_account_period_direction_and_amount():
    from decimal import Decimal
    from app.modules.ledger.historical_classification import bank_line_candidates
    tx = SimpleNamespace(id=42)
    candidates = {("2026-05", "out", Decimal("12")): [(tx, "100201")]}
    line = {"subject_code": "100201", "debit": "0", "credit": "12"}
    assert bank_line_candidates(line, "2026-05", candidates) == [42]
    assert bank_line_candidates(line, "2026-04", candidates) == []
    assert bank_line_candidates({**line, "subject_code": "100202"}, "2026-05", candidates) == []
    assert bank_line_candidates({**line, "debit": "12", "credit": "0"}, "2026-05", candidates) == []


def test_reconstruction_drafts_preserve_each_source_line_once_and_never_post():
    from app.modules.ledger.historical_classification import reconstruction_drafts
    v = SimpleNamespace(id=1, source_key="source:1", period_ym="2026-05", voucher_no="记-1", lines=[
        {"subject_code":"5602016","debit":"12.30","credit":"0","memo":"福利"},
        {"subject_code":"100201","debit":"0","credit":"12.30","memo":"付款"}])
    drafts = reconstruction_drafts([v])
    assert len(drafts) == 2
    assert all(not d["posting_allowed"] and d["source_key"] == "source:1" for d in drafts)
    assert sorted(l["line_no"] for d in drafts for l in d["lines"]) == [1, 2]
    assert drafts[0]["lines"][0]["debit"] == "12.30"


def test_reconstruction_audit_detects_missing_duplicate_and_changed_lines():
    from app.modules.ledger.historical_classification import reconstruction_drafts, audit_reconstruction_drafts
    v = SimpleNamespace(id=1, source_key="source:1", period_ym="2026-05", voucher_no="记-1", lines=[
        {"subject_code":"5602","debit":"12.30","credit":"0","memo":"费用"},
        {"subject_code":"1002","debit":"0","credit":"12.30","memo":"付款"}])
    drafts = reconstruction_drafts([v])
    assert audit_reconstruction_drafts([v], drafts)["issue_count"] == 0
    drafts[0]["lines"][0]["debit"] = "12.31"
    assert audit_reconstruction_drafts([v], drafts + drafts[:1])["issue_count"] == 3
    assert audit_reconstruction_drafts([v], drafts[:1])["issue_count"] == 2


def test_bank_review_requires_uniqueness_in_both_directions():
    from decimal import Decimal
    from app.modules.ledger.historical_classification import bank_movement_review
    line = {"subject_code":"100201", "debit":"10", "credit":"0"}
    v = SimpleNamespace(id=1, period_ym="2026-05", voucher_no="记-1", voucher_date="2026-05-01",
                        lines=[line, line, {**line, "debit":"20"}, {**line, "debit":"30"}])
    def tx(i, status):
        return SimpleNamespace(id=i, claim_status=status, tx_date="2026-05-01",
                               raw_summary="", counterparty_raw="")
    txs = {("2026-05","in",Decimal(10)):[(tx(1,"unclaimed"),"1002")],
           ("2026-05","in",Decimal(20)):[(tx(2,"claimed_direct"),"1002")]}
    rows = bank_movement_review([v], txs)
    assert [r["status"] for r in rows] == ["存在歧义","存在歧义","流水已有处理状态","无候选"]
    assert all(not r["posting_allowed"] for r in rows)


def test_document_references_are_complete_and_keep_ambiguity():
    from app.modules.ledger.historical_classification import explicit_document_references
    documents = {"SO123456": [{"id":1}, {"id":2}], "123456": [{"id":3}]}
    assert explicit_document_references("付款 SO1234567", documents) == {}
    assert explicit_document_references("采购so123456号", documents)["so123456"] == documents["SO123456"]
    assert explicit_document_references("单号123456", documents)["123456"] == documents["123456"]


def test_asset_payroll_reconciliation_compares_movements_and_balances():
    from app.modules.ledger.historical_classification import asset_payroll_reconciliation, asset_payroll_category
    period = SimpleNamespace(period_ym="2026-05", rows=[{
        "科目编码":"1601","科目名称":"固定资产","期初余额-借方":"1,000","期初余额-贷方":"0",
        "本期发生-借方":"100","本期发生-贷方":"20","期末余额-借方":"1,080","期末余额-贷方":"0"}])
    voucher = SimpleNamespace(period_ym="2026-05", voucher_no="记-1", lines=[
        {"subject_code":"160101","debit":"100","credit":"0"},
        {"subject_code":"160102","debit":"0","credit":"20"}])
    row = asset_payroll_reconciliation([period], [voucher])[0]
    assert row["status"] == "一致" and len(row["references"]) == 2
    voucher.lines[0]["debit"] = "99"
    assert asset_payroll_reconciliation([period], [voucher])[0]["status"] == "有差异"
    assert asset_payroll_category("560201", "管理人员工资") == "职工薪酬"
    assert asset_payroll_category("560201", "办公费") is None


def test_tax_comparison_keeps_red_signs_and_excludes_transfers():
    from decimal import Decimal
    from app.modules.ledger.historical_classification import tax_invoice_comparison
    invoices = [SimpleNamespace(id=1, direction="input", currency_code="CNY", period_ym="2026-05",
        is_red=True, tax_amount=Decimal("-13"), tax_status="pending")]
    voucher = SimpleNamespace(period_ym="2026-05", voucher_no="记-1", lines=[
        {"subject_code":"222100101","debit":"-13","credit":"0"},
        {"subject_code":"222100103","debit":"0","credit":"200"},
        {"subject_code":"222100105","debit":"0","credit":"30"}])
    rows = {r["direction"]:r for r in tax_invoice_comparison([voucher], invoices)}
    assert rows["input"]["status"] == "金额相同" and rows["input"]["red_count"] == 1
    assert rows["output"]["difference"] == "-30"
    assert rows["input"]["voucher_refs"] == ["记-1/1"]
