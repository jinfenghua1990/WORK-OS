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
