"""Dashboard calculations are fully testable without a database."""
from decimal import Decimal
from app.modules.projects.meeting_dashboard import contract_progress, summarize


def contract(id, direction, amount, paid, invoiced, status="signed"):
    row = {"id": id, "contract_no": str(id), "name": str(id), "direction": direction,
           "gross_amount": amount, "verified_payment": paid, "invoice_gross": invoiced, "status": status}
    return {**row, **contract_progress(row)}


def test_contract_progress_excess_and_inactive():
    r = contract(1, "expense", "100", "130", "30")
    assert r["payment_state"] == "excess" and Decimal(r["payment_excess"]) == 30
    assert r["invoice_state"] == "partial" and Decimal(r["invoice_remaining"]) == 70
    assert Decimal(r["payment_progress"]) == 130
    inactive = contract(2, "income", "100", "0", "0", "draft")
    assert inactive["payment_state"] == "inactive" and inactive["payment_remaining"] is None
    negative = contract(3, "expense", "100", "0", "-10")
    assert negative["invoice_state"] == "review" and Decimal(negative["invoice_remaining"]) == 110
    zero = contract(4, "income", "0", "0", "0")
    assert zero["payment_progress"] is None


def data():
    r = {
        "currency": "CNY",
        "contracts": [contract(1, "income", "1000", "500", "200"), contract(2, "expense", "200", "100", "100")],
        "contract_totals": {"income": {"contract_amount": "1000", "count": 1}, "expense": {"contract_amount": "200", "count": 1}},
        "unmatched_verified_payments": {"in": "50", "out": "20"}, "issue_details": [],
    }
    expense = {"id": 3, "description": "部分付款", "incurred_on": "2026-12-09", "payer_type": "company",
               "reimbursement_status": "none", "amount": "200", "paid_amount": "100", "unpaid_amount": "100",
               "self_paid_amount": "0", "missing_invoice_amount": "200", "invoice_state": "missing",
               "payment_state": "partial", "finance_links": [{"state": "verified", "bank_tx_id": 1, "amount": "100", "inherited_payment": True}]}
    employee = {**expense, "id": 4, "payer_type": "employee", "reimbursement_status": "pending", "amount": "50",
                "paid_amount": "50", "unpaid_amount": "0", "missing_invoice_amount": "0", "invoice_state": "matched",
                "payment_state": "paid", "finance_links": [{"state": "reimbursed", "bank_tx_id": 2, "amount": "50"}]}
    batch = {**employee, "id": 5, "payment_state": "batch_review",
             "finance_links": [{"state": "reimbursed", "bank_batch": True, "amount": "50"}]}
    funding = {"id": 1, "investor_name": "合作人", "committed_amount": "1000", "verified_amount": "400",
               "verified_outstanding": "600", "principal_return_verified": "100", "profit_distribution_verified": "10",
               "remaining_principal": "300", "investor_party_id": 1}
    return r, [expense, employee, batch], [funding]


def test_dashboard_does_not_double_count_reused_payment_or_funding():
    r, expenses, fundings = data()
    account = {"currency": "EUR", "profit": None}
    d = summarize(r, expenses, Decimal("700"), fundings, account)
    assert Decimal(d["cash_in"]) == 550
    assert Decimal(d["cash_out"]) == 170  # 100 contract + 20 unmatched + 50 exact reimbursement
    assert Decimal(d["cash_net"]) == 380
    assert Decimal(d["budget_surplus"]) == 300
    assert d["accounting"] == account and d["accounting"]["profit"] is None
    assert Decimal(d["funding"]["verified_amount"]) == 400
    assert Decimal(d["expenses"]["paid_amount"]) == 200
    assert d["issue_counts"]["expense_missing_invoice"] == 1
    assert d["issue_counts"]["expense_unpaid"] == 1
    assert d["issue_counts"]["expense_payment_review"] == 1
    assert d["issue_counts"]["funding_outstanding"] == 1
    assert d["issue_counts"]["contract_payment_remaining"] == 2
    assert summarize(r, expenses, None, fundings, account)["budget_surplus"] is None


def test_dashboard_zero_budget_is_not_missing():
    r, expenses, fundings = data()
    d = summarize(r, expenses, Decimal("0"), fundings, {})
    assert d["budget_total"] == "0" and Decimal(d["budget_surplus"]) == 1000


def test_dashboard_valid_no_contract_expense_not_reported_as_unmatched():
    r, expenses, fundings = data()
    r["issue_details"] = [{"kind":"unmatched_payment", "record_type":"expense", "record_id":3, "amount":"100", "currency":"CNY"}]
    d = summarize(r, expenses, None, fundings, {})
    assert "unmatched_payment" not in d["issue_counts"]


def test_inactive_contract_keeps_cash_and_review_visible():
    r, _, _ = data()
    r["contracts"].append(contract(9, "expense", "500", "70", "30", "terminated"))
    r["issue_details"].append({"kind": "inactive_contract", "record_type": "payment",
        "record_id": 8, "reference": "终止合同已付款", "amount": "70", "currency": "CNY"})
    d = summarize(r, [], None, [], {"profit": None})
    # Cash actually paid still belongs in the project; inactive commitments do not.
    assert Decimal(d["cash_out"]) == 190
    assert d["contract_expense"] == "200"
    assert d["issue_counts"]["inactive_contract"] == 1
    assert not any(x["kind"].startswith("contract_") and x["record_id"] == 9 for x in d["issue_details"])
