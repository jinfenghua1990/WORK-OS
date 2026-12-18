from __future__ import annotations

import secrets
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.config import get_settings
from app.core.database import build_engine, build_session_factory, get_db
from app.core.storage import LocalStorageBackend
from app.main import create_app
from app.modules.evidence.router import get_storage


@pytest.fixture()
def stage3_client(tmp_path: Path):
    settings = get_settings()
    test_db_url = settings.test_database_url or settings.database_url
    assert "workos_v2_test" in test_db_url

    test_engine = build_engine(test_db_url)
    test_session_factory = build_session_factory(test_engine)
    storage = LocalStorageBackend(tmp_path / "storage")

    def override_get_db():
        db = test_session_factory()
        try:
            yield db
        finally:
            db.close()

    app = create_app(settings)
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_storage] = lambda: storage

    try:
        with TestClient(app) as client:
            yield client, test_session_factory
    finally:
        test_engine.dispose()


def _login(client: TestClient, username: str, password: str = "WorkOS2026!") -> dict:
    res = client.post("/api/v1/foundation/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return res.json()


def test_stage3_l3_end_to_end_rules_and_controls(stage3_client) -> None:
    client, session_factory = stage3_client
    suffix = secrets.token_hex(3).upper()

    # Setup isolated entity, parties, business line, and open accounting periods
    _login(client, "jinfenghua")
    ent = client.post(
        "/api/v1/foundation/entities",
        json={"code": f"L3E{suffix}", "name": f"L3测试主体-{suffix}", "taxpayer_type": "general", "base_currency": "CNY"},
    )
    assert ent.status_code == 201, ent.text
    entity_id = ent.json()["id"]

    cust = client.post(
        "/api/v1/foundation/parties",
        json={"entity_id": entity_id, "code": f"C{suffix}", "name": f"测试客户-{suffix}", "party_roles": ["customer"]},
    ).json()
    supp = client.post(
        "/api/v1/foundation/parties",
        json={"entity_id": entity_id, "code": f"S{suffix}", "name": f"测试供应商-{suffix}", "party_roles": ["supplier"]},
    ).json()
    emp = client.post(
        "/api/v1/foundation/parties",
        json={"entity_id": entity_id, "code": f"E{suffix}", "name": f"垫付员工-{suffix}", "party_roles": ["employee"]},
    ).json()

    bls = client.get("/api/v1/foundation/business-lines").json()
    assert len(bls) >= 1
    bl_id = bls[0]["id"]

    accounts = client.get("/api/v1/ledger/accounts").json()
    acc_by_code = {a["code"]: a["id"] for a in accounts}

    for ym in ("2026-01", "2026-02", "2026-03", "2026-04"):
        p_res = client.post("/api/v1/ledger/periods", json={"entity_id": entity_id, "period_ym": ym, "is_opening": False})
        assert p_res.status_code == 201, p_res.text

    # Upload a tax declaration evidence file for later FIFO confirmation
    ev_res = client.post(
        "/api/v1/evidence/files/upload",
        data={"file_category": "tax_declaration", "entity_id": str(entity_id), "auto_process": "false"},
        files={"file": (f"vat_decl_{suffix}.pdf", f"%PDF-1.4 tax-decl-{suffix}".encode(), "application/pdf")},
    )
    assert ev_res.status_code == 201, ev_res.text
    decl_evidence_id = ev_res.json()["file"]["id"]

    # ------------------------------------------------------------------
    # 1. Six-stage import (bank CSV + input/output invoices CSV) -> sync-from-imports
    # ------------------------------------------------------------------
    bank_csv = (
        "交易日期,账户,流水号,收支方向,金额,币种,摘要\n"
        f"2026-01-10,1394,BK-{suffix}-01,收入,1000.00,CNY,客户回款\n"
        f"2026-01-12,1394,BK-{suffix}-02,支出,50.00,CNY,待查银行扣款\n"
    ).encode("utf-8-sig")
    up_bank = client.post(
        "/api/v1/evidence/files/upload",
        data={"file_category": "bank_statement", "entity_id": str(entity_id), "auto_process": "true"},
        files={"file": (f"银行流水_{suffix}.csv", bank_csv, "text/csv")},
    )
    assert up_bank.status_code == 201, up_bank.text
    bank_batch_id = up_bank.json()["file"]["processing"]["batch_id"]
    assert (
        client.post(
            f"/api/v1/evidence/import-batches/{bank_batch_id}/confirm-and-post",
            json={"note": "L3测试确认", "acknowledge_warnings": True},
        ).status_code
        == 200
    )

    sync1 = client.post(f"/api/v1/treasury/sync-from-imports?entity_id={entity_id}")
    assert sync1.status_code == 200, sync1.text
    assert sync1.json()["bank_transactions_created"] >= 2
    # Idempotency on second sync
    sync2 = client.post(f"/api/v1/treasury/sync-from-imports?entity_id={entity_id}")
    assert sync2.status_code == 200
    assert sync2.json()["bank_transactions_created"] == 0
    assert sync2.json()["bank_transactions_skipped"] >= 2

    txs = client.get(f"/api/v1/treasury/bank-transactions?entity_id={entity_id}").json()
    tx_in = next(t for t in txs if t["source_key"] == f"BK-{suffix}-01")
    tx_out = next(t for t in txs if t["source_key"] == f"BK-{suffix}-02")
    assert tx_in["original_headers"] == ["交易日期", "账户", "流水号", "收支方向", "金额", "币种", "摘要"]
    assert tx_in["original_cells"] == ["2026-01-10", "1394", f"BK-{suffix}-01", "收入", "1000.00", "CNY", "客户回款"]
    assert tx_in["source_file_name"] == f"银行流水_{suffix}.csv"
    assert tx_in["source_batch_code"].startswith("IMP-")

    # DB trigger MUST forbid mutating raw bank transaction columns
    with session_factory() as db:
        with pytest.raises(Exception):
            db.execute(text("UPDATE bank_transactions SET amount = 9999 WHERE id = :id"), {"id": tx_in["id"]})
            db.commit()
        db.rollback()

    # ------------------------------------------------------------------
    # 2. Bank Claim Rules: suspense (1999) + AR settlement (dual approval)
    # ------------------------------------------------------------------
    # Claim tx_out to 1999 suspense (never direct expense!)
    susp = client.post(
        f"/api/v1/treasury/bank-transactions/{tx_out['id']}/claim",
        json={"claim_mode": "suspense", "note": "暂挂待核实"},
    )
    assert susp.status_code == 200, susp.text
    assert susp.json()["status"] == "claimed_suspense"

    # Create AR subledger item (1000.00 CNY) and claim tx_in to settle it
    ar = client.post(
        "/api/v1/ledger/subledger-items",
        json={
            "item_type": "ar",
            "entity_id": entity_id,
            "party_id": cust["id"],
            "doc_date": "2026-01-05",
            "currency_code": "CNY",
            "orig_amount": "1000.00",
            "exchange_rate": "1.00000000",
            "memo": "测试应收",
            "auto_post_journal": True,
        },
    ).json()

    claim_ar = client.post(
        f"/api/v1/treasury/bank-transactions/{tx_in['id']}/claim",
        json={"claim_mode": "subledger", "subledger_item_id": ar["id"], "note": "核销客户应收"},
    )
    assert claim_ar.status_code == 200, claim_ar.text
    apr_bank_id = claim_ar.json()["approval_request_id"]

    # Self-approval MUST fail
    assert client.post(f"/api/v1/ledger/approvals/{apr_bank_id}/approve", json={"note": "self"}).status_code == 403

    # Second approver approves -> atomically settles AR & marks bank tx claimed_subledger
    _login(client, "limin")
    apr_ok = client.post(f"/api/v1/ledger/approvals/{apr_bank_id}/approve", json={"note": "复核核销通过"})
    assert apr_ok.status_code == 200, apr_ok.text

    _login(client, "jinfenghua")
    ar_after = next(s for s in client.get(f"/api/v1/ledger/subledger-items?entity_id={entity_id}").json() if s["id"] == ar["id"])
    assert ar_after["status"] == "settled"
    assert ar_after["remaining_orig_amount"] == "0.00"

    # ------------------------------------------------------------------
    # 3. Input & Output Invoice Isolation, Multi-Tax-Rate, Red Reversal & Tax Cert Approval
    # ------------------------------------------------------------------
    in_blue = client.post(
        "/api/v1/treasury/invoices/input",
        json={
            "entity_id": entity_id,
            "invoice_no": f"INV-IN-B-{suffix}",
            "issue_date": "2026-01-15",
            "party_id": supp["id"],
            "counterparty_name": supp["name"],
            "lines": [
                {"item_name": "咖啡豆原料(13%)", "tax_rate": "0.130000", "amount_excl_tax": "1000.00", "tax_amount": "130.00"},
                {"item_name": "物流服务(6%)", "tax_rate": "0.060000", "amount_excl_tax": "100.00", "tax_amount": "6.00"},
            ],
        },
    )
    assert in_blue.status_code == 200, in_blue.text
    in_blue_data = in_blue.json()
    assert in_blue_data["total_amount"] == "1236.00"
    assert len(in_blue_data["lines"]) == 2

    # Cross-direction red reversal MUST be blocked (trying to issue output red against input blue)
    bad_red = client.post(
        "/api/v1/treasury/invoices/output",
        json={
            "entity_id": entity_id,
            "invoice_no": f"INV-OUT-BADRED-{suffix}",
            "issue_date": "2026-01-16",
            "is_red": True,
            "original_invoice_id": in_blue_data["id"],
            "lines": [{"item_name": "错方向红冲", "tax_rate": "0.130000", "amount_excl_tax": "-100.00", "tax_amount": "-13.00"}],
        },
    )
    assert bad_red.status_code == 409
    assert bad_red.json()["code"] == "INVOICE_DIRECTION_ISOLATED"

    # Over-red-reversal MUST be blocked
    over_red = client.post(
        "/api/v1/treasury/invoices/input",
        json={
            "entity_id": entity_id,
            "invoice_no": f"INV-IN-OVER-{suffix}",
            "issue_date": "2026-01-16",
            "is_red": True,
            "original_invoice_id": in_blue_data["id"],
            "lines": [{"item_name": "超额红冲", "tax_rate": "0.130000", "amount_excl_tax": "-2000.00", "tax_amount": "-260.00"}],
        },
    )
    assert over_red.status_code == 409
    assert over_red.json()["code"] == "OVER_RED_REVERSAL_BLOCKED"

    # Cross-direction subledger link (input invoice -> AR) MUST be blocked
    bad_link = client.post(
        f"/api/v1/treasury/invoices/{in_blue_data['id']}/link-subledger",
        json={"subledger_item_id": ar["id"], "linked_amount": "100.00"},
    )
    assert bad_link.status_code == 409
    assert bad_link.json()["code"] == "INVOICE_DIRECTION_ISOLATED"

    # Tax certification change (pending -> verified_deductible -> non_deductible triggers VAT transfer-out JE)
    cert1 = client.post(
        f"/api/v1/treasury/invoices/{in_blue_data['id']}/tax-cert-change",
        json={"to_status": "verified_deductible", "event_date": "2026-01-20", "tax_period_ym": "2026-01"},
    )
    assert cert1.status_code == 200
    _login(client, "limin")
    assert client.post(f"/api/v1/ledger/approvals/{cert1.json()['id']}/approve", json={"note": "认证通过"}).status_code == 200

    _login(client, "jinfenghua")
    cert2 = client.post(
        f"/api/v1/treasury/invoices/{in_blue_data['id']}/tax-cert-change",
        json={"to_status": "non_deductible", "event_date": "2026-01-25", "tax_period_ym": "2026-01", "note": "集体福利转出"},
    )
    assert cert2.status_code == 200
    _login(client, "limin")
    assert client.post(f"/api/v1/ledger/approvals/{cert2.json()['id']}/approve", json={"note": "同意转出"}).status_code == 200
    _login(client, "jinfenghua")

    # ------------------------------------------------------------------
    # 4. Operating Expense Allocation & Open-Period Recall
    # ------------------------------------------------------------------
    exp = client.post(
        "/api/v1/treasury/expenses",
        json={
            "entity_id": entity_id,
            "expense_date": "2026-01-18",
            "account_id": acc_by_code["6602"],
            "currency_code": "CNY",
            "amount": "2000.00",
            "description": "公共仓库房租",
        },
    )
    assert exp.status_code == 200, exp.text
    exp_id = exp.json()["id"]

    alloc = client.post(
        f"/api/v1/treasury/expenses/{exp_id}/allocate",
        json={
            "allocation_date": "2026-01-19",
            "splits": [{"target_business_line_id": bl_id, "allocated_amount": "1200.00", "memo": "分摊至咖啡业务线"}],
        },
    )
    assert alloc.status_code == 200, alloc.text
    alloc_id = alloc.json()[0]["id"]

    recall = client.post(
        f"/api/v1/treasury/expense-allocations/{alloc_id}/recall",
        json={"recall_date": "2026-01-20", "reason": "比例调整撤回"},
    )
    assert recall.status_code == 200, recall.text
    assert recall.json()["status"] == "recalled"

    # ------------------------------------------------------------------
    # 5. Personal Advances (Hard Rule: 「见票报销，无票禁建」 + AP Transfer)
    # ------------------------------------------------------------------
    # No-invoice creation MUST be hard-blocked!
    no_inv_adv = client.post(
        "/api/v1/treasury/personal-advances",
        json={
            "entity_id": entity_id,
            "employee_party_id": emp["id"],
            "claim_date": "2026-01-22",
            "currency_code": "CNY",
            "items": [],
        },
    )
    assert no_inv_adv.status_code == 400
    assert no_inv_adv.json()["code"] == "INVOICE_REQUIRED_FOR_ADVANCE"

    # Missing invoice_id in item MUST also be hard-blocked!
    null_inv_adv = client.post(
        "/api/v1/treasury/personal-advances",
        json={
            "entity_id": entity_id,
            "employee_party_id": emp["id"],
            "claim_date": "2026-01-22",
            "currency_code": "CNY",
            "items": [{"invoice_id": None, "claim_mode": "expense", "amount": "100.00"}],
        },
    )
    assert null_inv_adv.status_code == 400
    assert null_inv_adv.json()["code"] == "INVOICE_REQUIRED_FOR_ADVANCE"

    # Create supplier AP item (500.00) and input invoice for AP creditor transfer test
    ap_item = client.post(
        "/api/v1/ledger/subledger-items",
        json={
            "item_type": "ap",
            "entity_id": entity_id,
            "party_id": supp["id"],
            "doc_date": "2026-01-10",
            "currency_code": "CNY",
            "orig_amount": "500.00",
            "exchange_rate": "1.00000000",
            "memo": "供应商应付",
            "auto_post_journal": True,
        },
    ).json()

    in_adv = client.post(
        "/api/v1/treasury/invoices/input",
        json={
            "entity_id": entity_id,
            "invoice_no": f"INV-ADV-{suffix}",
            "issue_date": "2026-01-21",
            "party_id": supp["id"],
            "lines": [{"item_name": "员工代付包材", "tax_rate": "0.130000", "amount_excl_tax": "442.48", "tax_amount": "57.52"}],
        },
    ).json()

    adv_res = client.post(
        "/api/v1/treasury/personal-advances",
        json={
            "entity_id": entity_id,
            "employee_party_id": emp["id"],
            "claim_date": "2026-01-22",
            "currency_code": "CNY",
            "memo": "员工代付供应商货款(债权转移)",
            "items": [
                {
                    "invoice_id": in_adv["id"],
                    "claim_mode": "ap_transfer",
                    "target_ap_subledger_id": ap_item["id"],
                    "amount": "500.00",
                }
            ],
        },
    )
    assert adv_res.status_code == 200, adv_res.text
    adv_apr_id = adv_res.json()["approval_request"]["id"]

    # Duplicate invoice binding MUST be blocked!
    dup_adv = client.post(
        "/api/v1/treasury/personal-advances",
        json={
            "entity_id": entity_id,
            "employee_party_id": emp["id"],
            "claim_date": "2026-01-22",
            "currency_code": "CNY",
            "items": [{"invoice_id": in_adv["id"], "claim_mode": "expense", "amount": "500.00"}],
        },
    )
    assert dup_adv.status_code == 409
    assert dup_adv.json()["code"] == "INVOICE_ALREADY_BOUND_TO_ADVANCE"

    # Approve personal advance -> transfers supplier AP -> employee AP atomically
    _login(client, "limin")
    assert client.post(f"/api/v1/ledger/approvals/{adv_apr_id}/approve", json={"note": "核票无误准予报销"}).status_code == 200
    _login(client, "jinfenghua")

    sls_after = client.get(f"/api/v1/ledger/subledger-items?entity_id={entity_id}").json()
    ap_after = next(s for s in sls_after if s["id"] == ap_item["id"])
    assert ap_after["status"] == "settled"
    assert any(s["item_type"] == "employee_ap" and s["orig_amount"] == "500.00" for s in sls_after)

    # ------------------------------------------------------------------
    # 6. General Taxpayer 13% Unbilled Pool FIFO Rolling & Over-Offset Hard Block
    # ------------------------------------------------------------------
    # Output invoices in 2026-01 (blue 6000 excl tax), 2026-02 (blue 3000), 2026-03 (blue 6000), 2026-04 (blue 2000)
    for ym, excl, tax, tag in [
        ("2026-01", "6000.00", "780.00", "M1"),
        ("2026-02", "3000.00", "390.00", "M2"),
        ("2026-03", "6000.00", "780.00", "M3"),
        ("2026-04", "2000.00", "260.00", "M4"),
    ]:
        out_inv = client.post(
            "/api/v1/treasury/invoices/output",
            json={
                "entity_id": entity_id,
                "invoice_no": f"INV-OUT-{tag}-{suffix}",
                "issue_date": f"{ym}-15",
                "counterparty_name": "电商零售汇总",
                "remark": f"订单号:TB2026{tag}{suffix}",
                "lines": [{"item_name": "咖啡成品", "tax_rate": "0.130000", "amount_excl_tax": excl, "tax_amount": tax}],
            },
        )
        assert out_inv.status_code == 200, out_inv.text
        assert f"TB2026{tag}{suffix}" in out_inv.json()["source_order_refs"]

    # Period 1: sales 10000 - invoiced 6000 = +4000 -> Cohort 1 (4000)
    r1 = client.post(
        "/api/v1/treasury/tax-reconciliations",
        json={"entity_id": entity_id, "period_ym": "2026-01", "tax_rate": "0.130000", "taxable_sales_excl_tax": "10000.00"},
    ).json()
    assert r1["unbilled_adjustment"] == "4000.00"
    # Confirm without evidence MUST fail
    assert client.post(f"/api/v1/treasury/tax-reconciliations/{r1['id']}/confirm", json={}).status_code == 400
    r1_ok = client.post(
        f"/api/v1/treasury/tax-reconciliations/{r1['id']}/confirm",
        json={"evidence_file_id": decl_evidence_id},
    )
    assert r1_ok.status_code == 200, r1_ok.text
    assert r1_ok.json()["closing_unbilled_pool"] == "4000.00"

    # Period 2: sales 5000 - invoiced 3000 = +2000 -> Cohort 2 (2000), total pool = 6000
    r2 = client.post(
        "/api/v1/treasury/tax-reconciliations",
        json={"entity_id": entity_id, "period_ym": "2026-02", "tax_rate": "0.130000", "taxable_sales_excl_tax": "5000.00"},
    ).json()
    r2_ok = client.post(
        f"/api/v1/treasury/tax-reconciliations/{r2['id']}/confirm",
        json={"evidence_file_id": decl_evidence_id},
    )
    assert r2_ok.status_code == 200
    assert r2_ok.json()["closing_unbilled_pool"] == "6000.00"

    # Period 3: sales 1000 - invoiced 6000 = -5000 -> FIFO offsets Cohort 1 (4000) + Cohort 2 (1000), remaining = 1000
    r3 = client.post(
        "/api/v1/treasury/tax-reconciliations",
        json={"entity_id": entity_id, "period_ym": "2026-03", "tax_rate": "0.130000", "taxable_sales_excl_tax": "1000.00"},
    ).json()
    r3_ok = client.post(
        f"/api/v1/treasury/tax-reconciliations/{r3['id']}/confirm",
        json={"evidence_file_id": decl_evidence_id},
    )
    assert r3_ok.status_code == 200, r3_ok.text
    r3_data = r3_ok.json()
    assert r3_data["closing_unbilled_pool"] == "1000.00"
    assert len(r3_data["offsets"]) == 2
    assert r3_data["offsets"][0]["cohort_source_period_ym"] == "2026-01"
    assert r3_data["offsets"][0]["offset_amount"] == "4000.00"
    assert r3_data["offsets"][1]["cohort_source_period_ym"] == "2026-02"
    assert r3_data["offsets"][1]["offset_amount"] == "1000.00"

    # Period 4: sales 0 - invoiced 2000 = -2000 > remaining 1000 -> HARD BLOCKED!
    r4 = client.post(
        "/api/v1/treasury/tax-reconciliations",
        json={"entity_id": entity_id, "period_ym": "2026-04", "tax_rate": "0.130000", "taxable_sales_excl_tax": "0.00"},
    ).json()
    r4_fail = client.post(
        f"/api/v1/treasury/tax-reconciliations/{r4['id']}/confirm",
        json={"evidence_file_id": decl_evidence_id},
    )
    assert r4_fail.status_code == 409
    assert r4_fail.json()["code"] == "UNBILLED_POOL_INSUFFICIENT"

    # Final sanity: Trial Balance for this test entity MUST be strictly balanced!
    tb = client.get(f"/api/v1/ledger/trial-balance?entity_id={entity_id}").json()
    assert tb["balanced"] is True
    assert tb["total_debit"] == tb["total_credit"]

    # Custom user table preferences (column order & visibility persistence)
    pref_key = f"treasury_bank_{suffix}"
    p_get0 = client.get(f"/api/v1/foundation/table-preferences/{pref_key}")
    assert p_get0.status_code == 200
    assert p_get0.json()["columns"] == []

    p_put = client.put(
        f"/api/v1/foundation/table-preferences/{pref_key}",
        json={
            "columns": [
                {"key": "amount", "visible": True, "order": 0},
                {"key": "raw_summary", "visible": False, "order": 1},
            ]
        },
    )
    assert p_put.status_code == 200
    p_get1 = client.get(f"/api/v1/foundation/table-preferences/{pref_key}")
    assert p_get1.status_code == 200
    assert len(p_get1.json()["columns"]) == 2
    assert p_get1.json()["columns"][0]["key"] == "amount"

    assert client.delete(f"/api/v1/foundation/table-preferences/{pref_key}").status_code == 200
    assert client.get(f"/api/v1/foundation/table-preferences/{pref_key}").json()["columns"] == []
