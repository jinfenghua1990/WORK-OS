"""Unit tests for exhibition investor funding cashflow ledger and audit fixes."""
from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.core.errors import AppError
from app.modules.projects import funding_settlement


def test_investor_cashflow_chronological_balances_and_strict_verification(monkeypatch):
    project = SimpleNamespace(
        id=101,
        project_no="ZH-20270101",
        name="2027 学术年会",
        entity_id=1,
        status="executing",
        budget_currency="CNY",
    )

    sample_fundings = [
        {
            "id": 11,
            "project_id": 101,
            "investor_name": "投资人甲",
            "investor_party_id": 501,
            "investor_party_name": "甲投资有限公司",
            "committed_amount": "200000.0000",
            "received_amount": "50000.0000",
            "verified_amount": "150000.0000",
            "verified_outstanding": "50000.0000",
            "arrival_status": "partial",
            "finance_state": "verified",
            "share_note": "优先退本金，利润按协议分配",
            "note": "",
            "principal_return_planned": "80000.0000",
            "principal_return_verified": "60000.0000",
            "remaining_principal": "90000.0000",
            "profit_distribution_planned": "10000.0000",
            "profit_distribution_verified": "10000.0000",
            "payout_pending_count": 1,
            "receipts": [
                {
                    "id": 1,
                    "amount": "50000.0000",
                    "received_on": "2026-12-01",
                    "account_name": "手工台账",
                    "note": "历史手工登记",
                }
            ],
            "finance_links": [
                {
                    "id": 201,
                    "state": "verified",
                    "amount": "150000.0000",
                    "currency": "CNY",
                    "date": "2026-12-02",
                    "bank_tx_id": 9001,
                    "reference": "BNK-IN-001",
                    "bank_account_name": "招行基本户",
                    "counterparty": "甲投资有限公司",
                    "accounts": [{"code": "2241", "name": "其他应付款"}],
                    "journal_entry_id": 7001,
                    "journal_entry_no": "记-202612-001",
                    "journal_period_ym": "2026-12",
                    "reason": "首期出资到账",
                }
            ],
            "payouts": [
                {
                    "id": 301,
                    "kind": "principal_return",
                    "amount": "60000.0000",
                    "planned_on": "2026-12-10",
                    "reason": "按协议退还部分本金",
                    "cancelled_at": None,
                    "cancel_reason": None,
                    "verified_amount": "60000.0000",
                    "finance_state": "verified",
                    "finance_links": [
                        {
                            "id": 202,
                            "state": "verified",
                            "amount": "60000.0000",
                            "currency": "CNY",
                            "date": "2026-12-12",
                            "bank_tx_id": 9002,
                            "reference": "BNK-OUT-001",
                            "bank_account_name": "招行基本户",
                            "counterparty": "甲投资有限公司",
                            "accounts": [{"code": "2241", "name": "其他应付款"}],
                            "journal_entry_id": 7002,
                            "journal_entry_no": "记-202612-002",
                            "journal_period_ym": "2026-12",
                            "reason": "退本金",
                        }
                    ],
                },
                {
                    "id": 302,
                    "kind": "principal_return",
                    "amount": "20000.0000",
                    "planned_on": "2026-12-20",
                    "reason": "二期退本计划（待银行付款）",
                    "cancelled_at": None,
                    "cancel_reason": None,
                    "verified_amount": "0",
                    "finance_state": "unmatched",
                    "finance_links": [],
                },
                {
                    "id": 303,
                    "kind": "profit_distribution",
                    "amount": "10000.0000",
                    "planned_on": "2026-12-25",
                    "reason": "按利润分配协议",
                    "cancelled_at": None,
                    "cancel_reason": None,
                    "verified_amount": "10000.0000",
                    "finance_state": "verified",
                    "finance_links": [
                        {
                            "id": 203,
                            "state": "verified",
                            "amount": "10000.0000",
                            "currency": "CNY",
                            "date": "2026-12-26",
                            "bank_tx_id": 9003,
                            "reference": "BNK-OUT-002",
                            "bank_account_name": "招行基本户",
                            "counterparty": "甲投资有限公司",
                            "accounts": [{"code": "2232", "name": "应付利润"}],
                            "journal_entry_id": 7003,
                            "journal_entry_no": "记-202612-003",
                            "journal_period_ym": "2026-12",
                            "reason": "利润分配",
                        }
                    ],
                },
                {
                    "id": 304,
                    "kind": "principal_return",
                    "amount": "5000.0000",
                    "planned_on": "2026-12-15",
                    "reason": "误填计划",
                    "cancelled_at": "2026-12-16T00:00:00+00:00",
                    "cancel_reason": "协议调整取消",
                    "verified_amount": "0",
                    "finance_state": "cancelled",
                    "finance_links": [],
                },
            ],
        },
        {
            "id": 12,
            "project_id": 101,
            "investor_name": "投资人乙",
            "investor_party_id": 502,
            "investor_party_name": "乙合伙企业",
            "committed_amount": "100000.0000",
            "received_amount": "0",
            "verified_amount": "100000.0000",
            "verified_outstanding": "0.0000",
            "arrival_status": "full",
            "finance_state": "verified",
            "share_note": "",
            "note": "",
            "principal_return_planned": "0",
            "principal_return_verified": "0",
            "remaining_principal": "100000.0000",
            "profit_distribution_planned": "0",
            "profit_distribution_verified": "0",
            "payout_pending_count": 0,
            "receipts": [],
            "finance_links": [
                {
                    "id": 204,
                    "state": "verified",
                    "amount": "100000.0000",
                    "currency": "CNY",
                    "date": "2026-12-05",
                    "bank_tx_id": 9004,
                    "reference": "BNK-IN-002",
                    "bank_account_name": "工行专户",
                    "counterparty": "乙合伙企业",
                    "accounts": [{"code": "2241", "name": "其他应付款"}],
                    "journal_entry_id": 7004,
                    "journal_entry_no": "记-202612-004",
                    "journal_period_ym": "2026-12",
                    "reason": "全额到账",
                }
            ],
            "payouts": [],
        },
    ]

    import importlib

    projects_router = importlib.import_module("app.modules.projects.router")
    monkeypatch.setattr(projects_router, "funding_rows", lambda db, pid: sample_fundings)
    monkeypatch.setattr(
        funding_settlement,
        "summary",
        lambda db, proj, fundings=None: {
            "accounting_currency": "CNY",
            "accounting_profit": "50000.0000",
            "profit_limit": "50000.0000",
            "unallocated_profit_limit": "40000.0000",
            "issues": ["投资人甲：有未核对或失效付款计划"],
        },
    )

    result = funding_settlement.cashflow(None, project)
    totals = result["totals"]
    assert totals["investor_count"] == 2
    assert Decimal(totals["committed_amount"]) == Decimal("300000")
    assert Decimal(totals["verified_inflow"]) == Decimal("250000")
    assert Decimal(totals["manual_receipt_amount"]) == Decimal("50000")
    assert Decimal(totals["principal_return_verified"]) == Decimal("60000")
    assert Decimal(totals["profit_distribution_verified"]) == Decimal("10000")
    assert Decimal(totals["verified_outflow"]) == Decimal("70000")
    assert Decimal(totals["planned_pending_outflow"]) == Decimal("20000")
    assert Decimal(totals["verified_net_cash"]) == Decimal("180000")
    assert Decimal(totals["remaining_principal"]) == Decimal("190000")

    # Verify chronological order and running verified balances
    entries = result["entries"]
    assert [e["entry_key"] for e in entries] == [
        "manual-receipt-1",  # 2026-12-01 (manual, does not change balance)
        "inflow-link-201",   # 2026-12-02 (+150k investor 11)
        "inflow-link-204",   # 2026-12-05 (+100k investor 12)
        "payout-301",        # 2026-12-12 (-60k principal return investor 11)
        "payout-304",        # 2026-12-15 (cancelled, does not change balance)
        "payout-302",        # 2026-12-20 (unmatched plan, does not change balance)
        "payout-303",        # 2026-12-26 (-10k profit distribution investor 11)
    ]

    # Manual receipt must NOT affect running balance
    assert entries[0]["counts_in_balance"] is False
    assert Decimal(entries[0]["investor_running_principal"]) == Decimal("0")
    assert Decimal(entries[0]["project_running_net_cash"]) == Decimal("0")

    # Verified inflow for investor 11
    assert Decimal(entries[1]["investor_running_principal"]) == Decimal("150000")
    assert Decimal(entries[1]["project_running_net_cash"]) == Decimal("150000")
    assert entries[1]["journal_entry_no"] == "记-202612-001"

    # Verified inflow for investor 12
    assert Decimal(entries[2]["investor_running_principal"]) == Decimal("100000")
    assert Decimal(entries[2]["project_running_net_cash"]) == Decimal("250000")

    # Verified principal return for investor 11
    assert Decimal(entries[3]["investor_running_principal"]) == Decimal("90000")
    assert Decimal(entries[3]["project_running_net_cash"]) == Decimal("190000")

    # Cancelled & pending payouts do NOT reduce verified balances
    assert Decimal(entries[4]["investor_running_principal"]) == Decimal("90000")
    assert Decimal(entries[4]["project_running_net_cash"]) == Decimal("190000")
    assert Decimal(entries[5]["investor_running_principal"]) == Decimal("90000")
    assert Decimal(entries[5]["project_running_net_cash"]) == Decimal("190000")

    # Profit distribution reduces net cash (not remaining principal)
    assert Decimal(entries[6]["investor_running_principal"]) == Decimal("90000")
    assert Decimal(entries[6]["investor_running_net_cash"]) == Decimal("80000")
    assert Decimal(entries[6]["project_running_net_cash"]) == Decimal("180000")

    # Scoped filter by funding_id
    scoped = funding_settlement.cashflow(None, project, funding_id=12)
    assert scoped["totals"]["investor_count"] == 1
    assert [e["entry_key"] for e in scoped["entries"]] == ["inflow-link-204"]

    with pytest.raises(AppError) as exc_info:
        funding_settlement.cashflow(None, project, funding_id=999)
    assert exc_info.value.status_code == 404


def test_register_invoice_expense_uses_check_session_int_without_attr_error():
    """Guard against regression of session.id AttributeError when check_session returns int."""
    import inspect
    from app.modules.projects.router import register_invoice_expense

    source = inspect.getsource(register_invoice_expense)
    assert "session.id if session else None" not in source
    assert "session_id = check_session(" in source


def test_multi_investor_pooled_expense_usage_and_reference_shares(monkeypatch):
    import importlib

    project = SimpleNamespace(
        id=202,
        project_no="ZH-20270501",
        name="2027 国际咖啡展",
        entity_id=1,
        status="executing",
        budget_currency="CNY",
    )

    sample_fundings = [
        {
            "id": 21,
            "project_id": 202,
            "investor_name": "投资人A",
            "investor_party_id": 601,
            "investor_party_name": "A投资合伙",
            "committed_amount": "150000.0000",
            "received_amount": "0",
            "verified_amount": "150000.0000",
            "verified_outstanding": "0.0000",
            "arrival_status": "full",
            "finance_state": "verified",
            "share_note": "",
            "note": "",
            "principal_return_planned": "0",
            "principal_return_verified": "0",
            "remaining_principal": "150000.0000",
            "profit_distribution_planned": "0",
            "profit_distribution_verified": "0",
            "payout_pending_count": 0,
            "receipts": [],
            "finance_links": [
                {
                    "id": 401,
                    "state": "verified",
                    "amount": "150000.0000",
                    "currency": "CNY",
                    "date": "2027-04-01",
                    "bank_tx_id": 9101,
                    "reference": "BNK-A1",
                    "bank_account_name": "招行基本户",
                    "counterparty": "A投资合伙",
                    "accounts": [{"code": "2241", "name": "其他应付款"}],
                    "journal_entry_id": 8101,
                    "journal_entry_no": "记-202704-001",
                    "journal_period_ym": "2027-04",
                    "reason": "出资到账",
                }
            ],
            "payouts": [],
        },
        {
            "id": 22,
            "project_id": 202,
            "investor_name": "投资人B",
            "investor_party_id": 602,
            "investor_party_name": "B创投",
            "committed_amount": "100000.0000",
            "received_amount": "0",
            "verified_amount": "100000.0000",
            "verified_outstanding": "0.0000",
            "arrival_status": "full",
            "finance_state": "verified",
            "share_note": "",
            "note": "",
            "principal_return_planned": "0",
            "principal_return_verified": "0",
            "remaining_principal": "100000.0000",
            "profit_distribution_planned": "0",
            "profit_distribution_verified": "0",
            "payout_pending_count": 0,
            "receipts": [],
            "finance_links": [
                {
                    "id": 402,
                    "state": "verified",
                    "amount": "100000.0000",
                    "currency": "CNY",
                    "date": "2027-04-02",
                    "bank_tx_id": 9102,
                    "reference": "BNK-B1",
                    "bank_account_name": "招行基本户",
                    "counterparty": "B创投",
                    "accounts": [{"code": "2241", "name": "其他应付款"}],
                    "journal_entry_id": 8102,
                    "journal_entry_no": "记-202704-002",
                    "journal_period_ym": "2027-04",
                    "reason": "出资到账",
                }
            ],
            "payouts": [],
        },
    ]

    sample_expenses = [
        {
            "id": 501,
            "incurred_on": "2027-04-10",
            "category": "booth",
            "description": "特装展位搭建",
            "payer_type": "project_fund",
            "payer_user_name": None,
            "contract_id": 11,
            "contract_no": "EXP-001",
            "contract_name": "展位搭建合同",
            "session_id": None,
            "amount": "80000.0000",
            "paid_amount": "60000.0000",
            "self_paid_amount": "0",
            "unpaid_amount": "20000.0000",
            "finance_state": "partial_payment",
            "reference_state": "pending",
            "payment_id": None,
            "payment_ids": [901],
            "invoice_references": [{"invoice_no": "INV-8001"}],
            "finance_links": [{"reference": "BNK-OUT-801"}],
            "note": "首付款已付",
        },
        {
            "id": 502,
            "incurred_on": "2027-04-12",
            "category": "venue",
            "description": "主展馆场地费（混合承担）",
            "payer_type": "mixed",
            "payer_user_name": None,
            "contract_id": None,
            "contract_no": None,
            "contract_name": None,
            "session_id": None,
            "amount": "20000.0000",
            "paid_amount": "15000.0000",
            "self_paid_amount": "0",
            "unpaid_amount": "5000.0000",
            "finance_state": "partial_payment",
            "reference_state": "pending",
            "payment_id": None,
            "payment_ids": [],
            "payer_splits": [
                {
                    "payer_type": "project_fund",
                    "amount": "15000.0000",
                    "finance_links": [{"state": "verified", "amount": "15000.0000"}],
                },
                {
                    "payer_type": "employee",
                    "amount": "5000.0000",
                    "finance_links": [],
                },
            ],
            "invoice_references": [],
            "finance_links": [],
            "note": "",
        },
    ]

    sample_payments = [
        # Already referenced by expense 501 — must NOT be double-counted
        {"id": 901, "direction": "out", "finance_state": "verified", "verified_amount": "60000.0000"},
        # Unlinked verified outbound payment (deposit) — counted in unlinked_outflow_payments
        {"id": 902, "direction": "out", "finance_state": "verified", "verified_amount": "5000.0000"},
        # Verified customer collection — included in project_total_cash_balance only
        {"id": 903, "direction": "in", "finance_state": "verified", "verified_amount": "40000.0000"},
    ]

    projects_router = importlib.import_module("app.modules.projects.router")
    monkeypatch.setattr(projects_router, "funding_rows", lambda db, pid: sample_fundings)
    monkeypatch.setattr(projects_router, "expense_rows", lambda db, pid: sample_expenses)
    monkeypatch.setattr(projects_router, "payment_rows", lambda db, pid: sample_payments)
    monkeypatch.setattr(
        funding_settlement,
        "summary",
        lambda db, proj, fundings=None: {
            "accounting_currency": "CNY",
            "accounting_profit": None,
            "profit_limit": None,
            "unallocated_profit_limit": None,
            "issues": [],
        },
    )

    res = funding_settlement.cashflow(object(), project)
    usage = res["expense_usage"]["summary"]
    assert Decimal(usage["expense_total"]) == Decimal("100000")
    assert Decimal(usage["project_fund_expense_total"]) == Decimal("95000")  # 80k + 15k split
    assert Decimal(usage["employee_expense_total"]) == Decimal("5000")
    assert Decimal(usage["verified_cash_paid_total"]) == Decimal("75000")  # 60k + 15k
    assert Decimal(usage["project_fund_verified_paid"]) == Decimal("75000")
    assert Decimal(usage["unpaid_total"]) == Decimal("25000")
    assert Decimal(usage["unlinked_outflow_payments"]) == Decimal("5000")
    assert Decimal(usage["total_verified_spend"]) == Decimal("80000")
    assert Decimal(usage["verified_operating_inflow"]) == Decimal("40000")
    assert Decimal(usage["pool_remaining_after_project_fund_expenses"]) == Decimal("175000")  # 250k - 75k
    assert Decimal(usage["pool_remaining_after_all_verified_expenses"]) == Decimal("170000")  # 250k - 80k
    assert Decimal(usage["project_total_cash_balance"]) == Decimal("210000")  # 250k + 40k - 80k
    assert usage["expense_to_funding_ratio_pct"] == "40.00"  # 100k / 250k
    assert usage["paid_to_funding_ratio_pct"] == "32.00"  # 80k / 250k

    # Per-investor contribution shares (60% / 40%) and reference expense shares
    inv_a, inv_b = res["investors"]
    assert inv_a["verified_share_pct"] == "60.00"
    assert inv_b["verified_share_pct"] == "40.00"
    assert Decimal(inv_a["reference_expense_share"]) == Decimal("60000")
    assert Decimal(inv_b["reference_expense_share"]) == Decimal("40000")
    assert Decimal(inv_a["reference_project_fund_expense_share"]) == Decimal("57000")
    assert Decimal(inv_b["reference_project_fund_expense_share"]) == Decimal("38000")

    # Category summary sorted descending by amount
    cats = res["expense_usage"]["by_category"]
    assert [c["category"] for c in cats] == ["booth", "venue"]
    assert cats[0]["share_of_expense_pct"] == "80.00"
    assert cats[0]["share_of_funding_pct"] == "32.00"


def test_finance_links_helpers_survive_missing_referenced_records():
    from types import SimpleNamespace
    from app.modules.projects import finance_links

    class MissingDB:
        def get(self, _model, _pk):
            return None

    db = MissingDB()
    assert finance_links._bank_tx_amount(db, 999) == Decimal("0")
    assert finance_links._bank_tx_amount(db, None) == Decimal("0")
    assert finance_links._payment_amount(db, 888) == Decimal("0")
    assert finance_links._payment_amount(db, None) == Decimal("0")

    class PresentDB:
        def get(self, _model, pk):
            return SimpleNamespace(amount=Decimal("123.45")) if pk == 1 else None

    assert finance_links._bank_tx_amount(PresentDB(), 1) == Decimal("123.45")
    assert finance_links._payment_amount(PresentDB(), 1) == Decimal("123.45")
