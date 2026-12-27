"""Isolated regression tests for Batch 2 (H-2, H-3, H-4, M-8) and Batch 4 (H-11, M-33)."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.core.errors import AppError
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import AuditLog, Entity, Party
from app.modules.projects.models import ExhibitionContract, ExhibitionProject
from app.modules.tax_integration import lemon_invoice
from app.modules.tax_integration.router import ContractMarkInvoicedIn, cloud_invoice_mark_contract_invoiced


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type, _compiler, **_kw):
    return "INTEGER"


def _make_session():
    engine = create_engine("sqlite:///:memory:")
    for tbl in (Entity.__table__, Party.__table__, AuditLog.__table__, ExhibitionProject.__table__, ExhibitionContract.__table__):
        tbl.create(bind=engine, checkfirst=True)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)()


def _actor() -> CurrentUser:
    return CurrentUser(
        id=1,
        username="approver",
        display_name="Approver",
        email="approver@test.local",
        roles={"owner", "finance_approver"},
        ip_address="127.0.0.1",
    )


def _sample_req(buyer_name="测试购方有限公司", amount="100.00", tax="6.00", gross="106.00"):
    return {
        "entity_id": 1,
        "invoice_type": 0,
        "buyer_type": 2,
        "buyer_name": buyer_name,
        "buyer_tax_id": "91330100MA20000001",
        "issuer": "开票员",
        "lines": [
            {
                "item_name": "*现代服务*技术服务费",
                "item_tax_classification_code": "3040201010000000000",
                "item_tax_classification_short_name": "现代服务",
                "tax_rate_type": 3,
                "amount": amount,
                "tax": tax,
                "amount_include_tax": gross,
            }
        ],
    }


def _fake_seller():
    return {
        "eiscid": "EISCID-001",
        "companyId": "COMP-001",
        "name": "浙江测试科技有限公司",
        "uscic": "91330100MA11111111",
        "taxpayerType": 1,
        "taxationRoleType": 1,
        "taxBureauLoginType": 1,
    }


def test_h4_tax_recalculation_rejects_mismatched_tax():
    seller = _fake_seller()
    # 100.00 * 6% = 6.00; submitting 10.00 tax even with 100 + 10 == 110 must fail
    bad_req = _sample_req(amount="100.00", tax="10.00", gross="110.00")
    with pytest.raises(AppError) as exc_info:
        lemon_invoice.build_lemon_invoice_payload(seller, bad_req)
    assert exc_info.value.code == "LINE_TAX_CALC_MISMATCH"
    assert exc_info.value.status_code == 422

    # Valid 6% line succeeds
    inv_obj, _ = lemon_invoice.build_lemon_invoice_payload(seller, _sample_req())
    assert inv_obj["totalTaxAmount"] == 6.0
    assert inv_obj["totalAmountWithTax"] == 106.0


def test_h2_and_h3_preview_binding_and_idempotency_reuse_across_timeout():
    db = _make_session()
    try:
        entity = SimpleNamespace(id=1, name="浙江测试科技有限公司", tax_id="91330100MA11111111")
        actor = _actor()
        req = _sample_req()

        idem_calls = {"count": 0}
        issue_calls: list[str] = []

        def fake_cli(args, payload=None, stdin_text=None):
            cmd = " ".join(args)
            if "invoice-immediate-flow" in cmd:
                return {"ok": True, "data": {"flowId": "FLOW-1"}}
            if "invoice-preview" in cmd:
                return {"ok": True, "data": {"batchId": "BATCH-1", "previewUrl": "https://example.test/p"}}
            if "idempotency-key-generate" in cmd:
                idem_calls["count"] += 1
                return {"ok": True, "data": {"idempotencyKey": f"IDEM-KEY-{idem_calls['count']}"}}
            if "invoice-issue" in cmd:
                issue_calls.append(payload["body"]["idempotencyKey"])
                if len(issue_calls) == 1:
                    raise AppError("TIMEOUT", "provider timeout", status_code=504)
                return {"state": 1000, "data": {"id": "INV-REMOTE-99"}}
            return {"ok": True}

        with (
            patch.object(lemon_invoice, "_ensure_invoice_context", return_value=_fake_seller()),
            patch.object(lemon_invoice, "_run_cli", side_effect=fake_cli),
            patch.object(lemon_invoice, "_restore_acc_context_if_configured"),
            patch.object(lemon_invoice, "_resolve_api_key_last_four", return_value="1234"),
        ):
            # 1. Preview persists snapshot
            prev = lemon_invoice.create_remote_preview(entity, req, actor, db)
            assert prev["batchId"] == "BATCH-1"
            assert prev["payloadHash"]

            # 2. H-3: Drifted payload after preview MUST be rejected with 409
            drifted = dict(_sample_req(buyer_name="被篡改的购方"), batch_id="BATCH-1", confirmation_text="确认开票")
            with pytest.raises(AppError) as drift_exc:
                lemon_invoice.issue_formal_invoice(entity, drifted, actor, db)
            assert drift_exc.value.code == "PREVIEW_SNAPSHOT_MISMATCH"
            assert drift_exc.value.status_code == 409

            # 3. H-2: First issue attempt commits idempotency key BEFORE provider timeout
            issue_req = dict(req, batch_id="BATCH-1", confirmation_text="确认开票")
            with pytest.raises(AppError) as timeout_exc:
                lemon_invoice.issue_formal_invoice(entity, issue_req, actor, db)
            assert timeout_exc.value.code == "TIMEOUT"
            assert idem_calls["count"] == 1

            # 4. Retry without providing idempotency_key MUST reuse persisted IDEM-KEY-1
            res = lemon_invoice.issue_formal_invoice(entity, issue_req, actor, db)
            assert res["outcome"] == "submitted"
            assert res["invoiceId"] == "INV-REMOTE-99"
            assert res["idempotencyKey"] == "IDEM-KEY-1"
            assert idem_calls["count"] == 1
            assert issue_calls == ["IDEM-KEY-1", "IDEM-KEY-1"]
    finally:
        db.close()


def test_h3_seller_tax_id_mismatch_fails_closed():
    entity = SimpleNamespace(id=1, name="浙江测试科技有限公司", tax_id="91330100MA99999999")
    cfg = SimpleNamespace(
        lemonclaw_api_key="dummy",
        lemonclaw_invoice_eiscid="",
        lemonclaw_invoice_live_enabled=True,
        lemonclaw_launcher_path=__file__,
    )

    def fake_cli(args, payload=None, stdin_text=None):
        cmd = " ".join(args)
        if "auth status" in cmd:
            return {"status": "authenticated"}
        if "account list" in cmd:
            return {"data": [{"companyName": "浙江测试科技有限公司", "eiscid": "E1", "index": 1}]}
        if "account select" in cmd:
            return {"ok": True, "eiscid": "E1"}
        if "company-detail" in cmd:
            return {
                "state": 1000,
                "data": {
                    "companyName": "浙江测试科技有限公司",
                    "uscic": "91330100MA11111111",
                    "taxpayerType": 1,
                    "eiscid": "E1",
                },
            }
        return {"ok": True}

    with patch.object(lemon_invoice, "_run_cli", side_effect=fake_cli):
        with pytest.raises(AppError) as exc_info:
            lemon_invoice._ensure_invoice_context(cfg, entity)
        assert exc_info.value.code == "LEMON_INVOICE_SELLER_TAXID_MISMATCH"
        assert exc_info.value.status_code == 409


def test_m8_mark_contract_invoiced_works_and_guards_buyer():
    db = _make_session()
    try:
        actor = _actor()
        ent = Entity(id=1, code="E1", name="测试主体", base_currency="CNY")
        party = Party(id=10, code="P1", name="正确客户有限公司")
        proj = ExhibitionProject(id=1, entity_id=1, business_line_id=1, project_no="PRJ-1", name="测试展会", created_by=1)
        contract = ExhibitionContract(
            id=5,
            project_id=1,
            contract_no="HT-2026-001",
            name="展位收入合同",
            direction="income",
            contract_role="income_main",
            party_id=10,
            gross_amount=Decimal("10000.00"),
            status="signed",
            created_by=1,
        )
        db.add_all([ent, party, proj, contract])
        db.commit()

        # Missing contract returns proper 404 AppError
        with pytest.raises(AppError) as nf:
            cloud_invoice_mark_contract_invoiced(
                999, ContractMarkInvoicedIn(invoice_no="26330001"), db=db, actor=actor
            )
        assert nf.value.code == "CONTRACT_NOT_FOUND"
        assert nf.value.status_code == 404

        # Mismatched buyer returns 409
        with pytest.raises(AppError) as mm:
            cloud_invoice_mark_contract_invoiced(
                5,
                ContractMarkInvoicedIn(invoice_no="26330001", buyer_name="错误客户有限公司"),
                db=db,
                actor=actor,
            )
        assert mm.value.code == "CONTRACT_BUYER_MISMATCH"
        assert mm.value.status_code == 409

        # Matching buyer succeeds and writes audit log cleanly
        res = cloud_invoice_mark_contract_invoiced(
            5,
            ContractMarkInvoicedIn(invoice_no="26330001", invoice_id="INV-1", buyer_name="正确客户有限公司"),
            db=db,
            actor=actor,
        )
        assert res["ok"] is True
        assert "[已开票 26330001" in res["note"]
        log = db.query(AuditLog).filter(AuditLog.action == "contract_mark_invoiced").one()
        assert log.actor_username == "approver"
        assert log.after_snapshot["invoice_no"] == "26330001"
    finally:
        db.close()


def test_h11_and_m33_ci_workflow_gates():
    root = Path(__file__).resolve().parents[2]
    workflows = root / ".github" / "workflows"
    deploy_yml = (workflows / "deploy-cloud-run.yml").read_text(encoding="utf-8")
    full_reg_yml = (workflows / "full-regression.yml").read_text(encoding="utf-8")
    daily_sync_yml = (workflows / "daily-lemon-invoice-sync.yml").read_text(encoding="utf-8")
    e2e_live_yml = (workflows / "e2e-live-menus.yml").read_text(encoding="utf-8")
    mig_yml = (workflows / "lemon-ledger-migration.yml").read_text(encoding="utf-8")

    assert "workflow_call:" in full_reg_yml
    assert "uses: ./.github/workflows/full-regression.yml" in deploy_yml
    assert "needs: [verify, full-regression]" in deploy_yml

    # Obsolete / ungated workflows must stay removed
    assert not (workflows / "tax-schema-migration.yml").exists()
    assert not (workflows / "sync-neon-users.yml").exists()
    assert not (workflows / "deploy-cx23.yml").exists()

    # Production concurrency & branch guards
    assert "group: work-os-production" in daily_sync_yml
    assert "github.ref == 'refs/heads/main'" in daily_sync_yml
    assert "inputs.base_url" not in e2e_live_yml
    assert "github.ref == 'refs/heads/main'" in e2e_live_yml
    assert "upload-artifact" not in mig_yml
