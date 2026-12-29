"""Unit tests for the LemonCloud formal e-invoicing 5-step pipeline."""

from __future__ import annotations

import types
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.core.errors import AppError
from app.modules.tax_integration import lemon_invoice


def _fake_cfg(**overrides):
    defaults = {
        "lemonclaw_invoice_live_enabled": True,
        "lemonclaw_launcher_path": __file__,  # exists on disk
        "lemonclaw_api_key": "sk-secret-value-9Z8Y",
        "lemonclaw_invoice_eiscid": "eisc-001",
        "lemonclaw_expected_asid": None,
        "lemonclaw_expected_serviceid": None,
    }
    defaults.update(overrides)
    return types.SimpleNamespace(**defaults)


def _fake_entity():
    return types.SimpleNamespace(id=1, name="浙江柴本网络科技有限公司", tax_id="91331021MA2HJK362B")


def _fake_user():
    return types.SimpleNamespace(id=1, username="owner", ip_address="127.0.0.1")


def _base_req(**overrides):
    req = {
        "invoice_type": 0,
        "buyer_type": 2,
        "buyer_name": "测试客户有限公司",
        "buyer_tax_id": "91330100MA2EXAMPLE",
        "remark": "测试备注",
        "issuer": "财务",
        "lines": [
            {
                "item_name": "*会议展览服务*会议服务费",
                "item_tax_classification_code": "3070201020000000000",
                "item_tax_classification_short_name": "会议展览服务",
                "spec": "",
                "unit": "项",
                "quantity": 1,
                "unit_price": 100.0,
                "tax_rate_type": 3,
                "amount": "100.00",
                "tax": "6.00",
                "amount_include_tax": "106.00",
            }
        ],
    }
    req.update(overrides)
    return req


class LemonInvoiceTests(unittest.TestCase):
    def test_fail_closed_when_live_disabled(self):
        cfg = _fake_cfg(lemonclaw_invoice_live_enabled=False)
        with patch.object(lemon_invoice, "get_settings", return_value=cfg):
            st = lemon_invoice.get_invoice_status(_fake_entity())
            self.assertFalse(st["ready"])
            self.assertIn("LEMONCLAW_INVOICE_LIVE_ENABLED", st["reason"])
            with self.assertRaises(AppError) as ctx:
                lemon_invoice.fetch_seller_company(_fake_entity())
            self.assertEqual(ctx.exception.status_code, 403)
            self.assertEqual(ctx.exception.code, "LEMON_INVOICE_DISABLED")

    def test_tax_rate_enum_guards(self):
        seller_general = {
            "eiscid": "eisc-001",
            "companyId": "comp-001",
            "name": "浙江柴本网络科技有限公司",
            "uscic": "91331021MA2HJK362B",
            "taxpayerType": 2,
        }
        # Reject taxRateType 12
        bad = _base_req()
        bad["lines"][0]["tax_rate_type"] = 12
        with self.assertRaises(AppError) as ctx:
            lemon_invoice.build_lemon_invoice_payload(seller_general, bad)
        self.assertEqual(ctx.exception.code, "TAX_RATE_TYPE_INVALID")

        # Reject special invoice with zero-tax types (9/10/11)
        for zt in (9, 10, 11):
            sp = _base_req(invoice_type=1)
            sp["lines"][0].update({"tax_rate_type": zt, "amount": "100.00", "tax": "0.00", "amount_include_tax": "100.00"})
            with self.assertRaises(AppError) as ctx:
                lemon_invoice.build_lemon_invoice_payload(seller_general, sp)
            self.assertEqual(ctx.exception.code, "SPECIAL_ZERO_TAX_FORBIDDEN")

        # Reject mixing 不征税 (11) with taxed rate
        mixed = _base_req()
        mixed["lines"].append({
            "item_name": "不征税项目",
            "item_tax_classification_code": "6010000000000000000",
            "item_tax_classification_short_name": "不征税",
            "tax_rate_type": 11,
            "amount": "50.00",
            "tax": "0.00",
            "amount_include_tax": "50.00",
        })
        with self.assertRaises(AppError) as ctx:
            lemon_invoice.build_lemon_invoice_payload(seller_general, mixed)
        self.assertEqual(ctx.exception.code, "NON_TAXABLE_MIX_FORBIDDEN")

        # Require reason for small-scale 3%
        seller_small = {**seller_general, "taxpayerType": 1}
        s3 = _base_req()
        s3["lines"][0].update({"tax_rate_type": 5, "amount": "100.00", "tax": "3.00", "amount_include_tax": "103.00"})
        with self.assertRaises(AppError) as ctx:
            lemon_invoice.build_lemon_invoice_payload(seller_small, s3)
        self.assertEqual(ctx.exception.code, "SMALL_SCALE_3PCT_REASON_REQUIRED")

        s3["giving_up_reason"] = 1
        inv_obj, vctx = lemon_invoice.build_lemon_invoice_payload(seller_small, s3)
        self.assertEqual(inv_obj["givingUpOnePercentTaxRateDiscountReasonType"], 1)
        self.assertEqual(vctx["sellerTaxpayerType"], 1)

    def test_full_five_step_flow_and_api_key_redaction(self):
        cfg = _fake_cfg()
        calls: list[tuple[list[str], dict | None]] = []

        def fake_cli(args, payload=None, stdin_text=None):
            calls.append((args, payload))
            if args == ["auth", "status"]:
                return {"status": "authenticated"}
            if args[:2] == ["account", "list"]:
                return {"ok": True, "result": {"candidates": [{"eiscid": "eisc-001", "name": "浙江柴本网络科技有限公司", "index": 1}]}}
            if args[:2] == ["account", "select"]:
                return {"ok": True}
            if args[:4] == ["action", "run", "invoice", "company-detail"]:
                return {"state": 1000, "data": {"companyId": "comp-001", "companyName": "浙江柴本网络科技有限公司", "uscic": "91331021MA2HJK362B", "taxpayerType": 2}}
            if args[:4] == ["action", "run", "invoice", "tax-item-batch-resolve"]:
                return {"state": 1000, "data": [{"index": 0, "taxClassificationCode": "3070201020000000000", "taxClassificationShortName": "会议展览服务", "taxRate": "6%", "msg": []}]}
            if args[:4] == ["action", "run", "invoice", "invoice-immediate-flow"]:
                return {"ok": True, "data": {"flowId": "flow-123"}}
            if args[:4] == ["action", "run", "invoice", "invoice-preview"]:
                return {"ok": True, "data": {"batchId": "batch-456", "previewUrl": "https://fph5.ningmengyun.com/preview?batchId=batch-456"}}
            if args[:4] == ["action", "run", "invoice", "invoice-save-draft"]:
                return {"ok": True, "state": 1000, "data": {"draftId": "drf-1"}}
            if args[:4] == ["action", "run", "invoice", "idempotency-key-generate"]:
                return {"ok": True, "data": {"idempotencyKey": "11111111-2222-4333-8444-555555555555"}}
            if args[:4] == ["action", "run", "invoice", "invoice-issue"]:
                return {"state": 1000, "data": {"id": "inv-uuid-999"}}
            if args[:4] == ["action", "run", "invoice", "invoice-issue-result"]:
                return {
                    "state": 1000,
                    "data": {
                        "shouldContinuePolling": False,
                        "invoiceState": 30,
                        "digitalInvoiceCode": "26332000009999999999",
                        "pdfDownloadUrl": "https://example.com/inv.pdf",
                    },
                }
            raise AssertionError(f"unexpected CLI call: {args}")

        db = MagicMock()
        preview_snap_holder = {"log": None}
        attempt_holder = {"log": None}

        def fake_write_audit(_db, **kw):
            if kw.get("action") == "lemon_invoice_preview":
                preview_snap_holder["log"] = SimpleNamespace(after_snapshot=kw.get("after_snapshot"))
            elif kw.get("action") == "lemon_invoice_issue_attempt":
                attempt_holder["log"] = SimpleNamespace(after_snapshot=kw.get("after_snapshot"))

        db.execute.side_effect = [
            MagicMock(scalar_one_or_none=MagicMock(side_effect=lambda: preview_snap_holder["log"])),
            MagicMock(scalar_one_or_none=MagicMock(side_effect=lambda: preview_snap_holder["log"])),
            MagicMock(scalar_one_or_none=MagicMock(side_effect=lambda: attempt_holder["log"])),
        ]
        with patch.object(lemon_invoice, "get_settings", return_value=cfg), \
             patch.object(lemon_invoice, "_run_cli", side_effect=fake_cli), \
             patch.object(lemon_invoice, "write_audit_log", side_effect=fake_write_audit):
            entity = _fake_entity()
            user = _fake_user()

            seller = lemon_invoice.fetch_seller_company(entity)
            self.assertEqual(seller["taxpayerType"], 2)

            resolved = lemon_invoice.resolve_tax_items(entity, [{"item_name": "*会议展览服务*会议服务费", "tax_rate_text": "6%"}])
            self.assertTrue(resolved["items"][0]["ok"])
            self.assertEqual(resolved["items"][0]["tax_rate_type"], 3)

            prev = lemon_invoice.create_remote_preview(entity, _base_req(), user, db)
            self.assertEqual(prev["batchId"], "batch-456")

            draft = lemon_invoice.save_remote_draft(entity, {**_base_req(), "batch_id": "batch-456"}, user, db)
            self.assertTrue(draft["ok"])

            issued = lemon_invoice.issue_formal_invoice(
                entity,
                {**_base_req(), "batch_id": "batch-456", "confirmation_text": "确认开票"},
                user,
                db,
            )
            self.assertEqual(issued["outcome"], "submitted")
            self.assertEqual(issued["invoiceId"], "inv-uuid-999")

            # Verify apiKeyLastFour uses last 4 chars and full API key never leaks into body
            issue_calls = [p for a, p in calls if a[:4] == ["action", "run", "invoice", "invoice-issue"]]
            self.assertEqual(len(issue_calls), 1)
            body = issue_calls[0]["body"]
            self.assertEqual(body["apiKeyLastFour"], "9Z8Y")
            self.assertNotIn("sk-secret-value-9Z8Y", str(issue_calls[0]))

            res = lemon_invoice.poll_issue_result(entity, "eisc-001", "inv-uuid-999")
            self.assertTrue(res["ok"])
            self.assertFalse(res["shouldContinuePolling"])
            self.assertEqual(res["invoiceState"], 30)
            self.assertEqual(res["digitalInvoiceCode"], "26332000009999999999")

    def test_auth_required_preserves_idempotency_key_and_auth_link(self):
        cfg = _fake_cfg()
        gen_count = 0

        def fake_cli(args, payload=None, stdin_text=None):
            nonlocal gen_count
            if args == ["auth", "status"]:
                return {"status": "authenticated"}
            if args[:2] == ["account", "list"]:
                return {"ok": True, "result": {"candidates": [{"eiscid": "eisc-001", "name": "浙江柴本网络科技有限公司"}]}}
            if args[:4] == ["action", "run", "invoice", "company-detail"]:
                return {"state": 1000, "data": {"companyId": "comp-777", "companyName": "浙江柴本网络科技有限公司", "uscic": "91331021MA2HJK362B", "taxpayerType": 2}}
            if args[:4] == ["action", "run", "invoice", "idempotency-key-generate"]:
                gen_count += 1
                return {"ok": True, "data": {"idempotencyKey": "idem-keep-001"}}
            if args[:4] == ["action", "run", "invoice", "invoice-issue"]:
                return {
                    "state": 2001,
                    "data": {
                        "validationFailureType": "DIGITAL_INVOICE_AUTH",
                        "validationFailureMessage": "请先完成数电授权",
                    },
                }
            raise AssertionError(f"unexpected call: {args}")

        db = MagicMock()
        seller_ctx = {
            "eiscid": "eisc-001",
            "companyId": "comp-777",
            "name": "浙江柴本网络科技有限公司",
            "uscic": "91331021MA2HJK362B",
            "taxpayerType": 2,
        }
        inv_obj, _ = lemon_invoice.build_lemon_invoice_payload(seller_ctx, _base_req())
        phash = lemon_invoice._canonical_invoice_hash(1, "91331021MA2HJK362B", inv_obj)
        preview_log = SimpleNamespace(
            after_snapshot={"entity_id": 1, "batch_id": "batch-1", "seller_uscic": "91331021MA2HJK362B", "payload_hash": phash}
        )
        attempt_holder = {"log": None}

        def fake_write_audit2(_db, **kw):
            if kw.get("action") == "lemon_invoice_issue_attempt":
                attempt_holder["log"] = SimpleNamespace(after_snapshot=kw.get("after_snapshot"))

        db.execute.side_effect = [
            MagicMock(scalar_one_or_none=MagicMock(return_value=preview_log)),
            MagicMock(scalar_one_or_none=MagicMock(side_effect=lambda: attempt_holder["log"])),
            MagicMock(scalar_one_or_none=MagicMock(return_value=preview_log)),
            MagicMock(scalar_one_or_none=MagicMock(side_effect=lambda: attempt_holder["log"])),
        ]
        with patch.object(lemon_invoice, "get_settings", return_value=cfg), \
             patch.object(lemon_invoice, "_run_cli", side_effect=fake_cli), \
             patch.object(lemon_invoice, "write_audit_log", side_effect=fake_write_audit2):
            out1 = lemon_invoice.issue_formal_invoice(
                _fake_entity(),
                {**_base_req(), "batch_id": "batch-1", "confirmation_text": "确认开票"},
                _fake_user(),
                db,
            )
            self.assertEqual(out1["outcome"], "auth_required")
            self.assertEqual(out1["idempotencyKey"], "idem-keep-001")
            self.assertEqual(out1["authLink"], "https://fph5.ningmengyun.com/DigitalAuth?companyId=comp-777")
            self.assertEqual(gen_count, 1)

            # Retry with preserved key must NOT call idempotency-key-generate again
            out2 = lemon_invoice.issue_formal_invoice(
                _fake_entity(),
                {**_base_req(), "batch_id": "batch-1", "confirmation_text": "已完成认证，重新开票", "idempotency_key": "idem-keep-001"},
                _fake_user(),
                db,
            )
            self.assertEqual(out2["idempotencyKey"], "idem-keep-001")
            self.assertEqual(gen_count, 1)

    def test_eiscid_resolution_fallbacks(self):
        cfg = _fake_cfg(lemonclaw_invoice_eiscid=None)

        # Case 1: candidate uses eisCompanyId directly
        def fake_cli_alias(args, payload=None, stdin_text=None):
            if args == ["auth", "status"]:
                return {"status": "authenticated"}
            if args[:2] == ["account", "list"]:
                return {"ok": True, "result": {"candidates": [{"eisCompanyId": "eis-alias-1", "name": "浙江柴本网络科技有限公司"}]}}
            if args[:4] == ["action", "run", "invoice", "company-detail"]:
                self.assertEqual(payload["body"]["eiscid"], "eis-alias-1")
                return {"state": 1000, "data": {"companyId": "eis-alias-1", "companyName": "浙江柴本网络科技有限公司", "uscic": "91331021MA2HJK362B", "taxpayerType": 2}}
            raise AssertionError(f"unexpected call: {args}")

        with patch.object(lemon_invoice, "get_settings", return_value=cfg), \
             patch.object(lemon_invoice, "_run_cli", side_effect=fake_cli_alias):
            seller = lemon_invoice.fetch_seller_company(_fake_entity())
            self.assertEqual(seller["eiscid"], "eis-alias-1")

        # Case 2: candidate only has index + name, resolves after account select -> account current
        called = []

        def fake_cli_current(args, payload=None, stdin_text=None):
            called.append(args)
            if args == ["auth", "status"]:
                return {"status": "authenticated"}
            if args[:2] == ["account", "list"]:
                return {"ok": True, "result": {"candidates": [{"index": 2, "name": "浙江柴本网络科技有限公司"}]}}
            if args[:2] == ["account", "select"]:
                return {"ok": True}
            if args[:2] == ["account", "current"]:
                return {"ok": True, "result": {"activeProduct": "invoice", "current": {"serviceid": "svc-999", "name": "浙江柴本网络科技有限公司"}}}
            if args[:4] == ["action", "run", "invoice", "company-detail"]:
                self.assertEqual(payload["body"]["eiscid"], "svc-999")
                return {"state": 1000, "data": {"companyId": "comp-999", "companyName": "浙江柴本网络科技有限公司", "uscic": "91331021MA2HJK362B", "taxpayerType": 2}}
            raise AssertionError(f"unexpected call: {args}")

        with patch.object(lemon_invoice, "get_settings", return_value=cfg), \
             patch.object(lemon_invoice, "_run_cli", side_effect=fake_cli_current):
            seller = lemon_invoice.fetch_seller_company(_fake_entity())
            self.assertEqual(seller["eiscid"], "comp-999")
            self.assertIn(["account", "select", "--index", "2"], called)
            self.assertIn(["account", "current"], called)

        # Case 3: real LemonClaw SKILL.md flow — account list omits eiscid, Runtime injects it on company-detail
        called_runtime = []

        def fake_cli_runtime_inject(args, payload=None, stdin_text=None):
            called_runtime.append((args, payload))
            if args == ["auth", "status"]:
                return {"status": "authenticated"}
            if args[:2] == ["account", "list"]:
                return {
                    "ok": True,
                    "result": {
                        "candidates": [
                            {
                                "index": 1,
                                "accountSetName": "浙江柴本网络科技有限公司",
                                "product": "invoice",
                                "productName": "云发票",
                                "accountSource": "normal",
                            }
                        ]
                    },
                }
            if args[:2] == ["account", "select"]:
                self.assertEqual(args, ["account", "select", "--index", "1"])
                return {"ok": True}
            if args[:2] == ["account", "current"]:
                return {"ok": True, "result": {"activeProduct": "invoice", "current": {}}}
            if args[:4] == ["action", "run", "invoice", "company-detail"]:
                self.assertEqual(payload, {"body": {}})
                return {
                    "state": 1000,
                    "data": {
                        "companyId": "comp-runtime-001",
                        "companyName": "浙江柴本网络科技有限公司",
                        "uscic": "91331021MA2HJK362B",
                        "taxpayerType": 2,
                    },
                }
            raise AssertionError(f"unexpected call: {args}")

        with patch.object(lemon_invoice, "get_settings", return_value=cfg), \
             patch.object(lemon_invoice, "_run_cli", side_effect=fake_cli_runtime_inject):
            seller = lemon_invoice.fetch_seller_company(_fake_entity())
            self.assertEqual(seller["eiscid"], "comp-runtime-001")
            self.assertEqual(seller["companyId"], "comp-runtime-001")
            self.assertEqual(seller["taxpayerType"], 2)

        # Case 4: company-detail returns UUID under "id" (no companyId/eiscid)
        def fake_cli_detail_id(args, payload=None, stdin_text=None):
            if args == ["auth", "status"]:
                return {"status": "authenticated"}
            if args[:2] == ["account", "list"]:
                return {"ok": True, "result": {"candidates": [{"index": 1, "accountSetName": "浙江柴本网络科技有限公司"}]}}
            if args[:2] == ["account", "select"]:
                return {"ok": True}
            if args[:2] == ["account", "current"]:
                return {"ok": True, "result": {"activeProduct": "invoice", "current": {}}}
            if args[:4] == ["action", "run", "invoice", "company-detail"]:
                return {
                    "state": 1000,
                    "data": {
                        "id": "comp-uuid-001",
                        "companyName": "浙江柴本网络科技有限公司",
                        "uscic": "91331021MA2HJK362B",
                        "taxpayerType": 2,
                    },
                }
            raise AssertionError(f"unexpected call: {args}")

        with patch.object(lemon_invoice, "get_settings", return_value=cfg), \
             patch.object(lemon_invoice, "_run_cli", side_effect=fake_cli_detail_id):
            seller = lemon_invoice.fetch_seller_company(_fake_entity())
            self.assertEqual(seller["eiscid"], "comp-uuid-001")
            self.assertEqual(seller["companyId"], "comp-uuid-001")
            inv_empty, _ = lemon_invoice.build_lemon_invoice_payload({**seller, "companyId": ""}, _base_req())
            self.assertNotIn("companyId", inv_empty)

    def test_cli_python_executable_prefers_python_exe_over_pythonw_on_windows(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            py = Path(tmp) / "python.exe"
            pyw = Path(tmp) / "pythonw.exe"
            py.write_text("", encoding="utf-8")
            pyw.write_text("", encoding="utf-8")
            from types import SimpleNamespace
            with patch.object(lemon_invoice, "os", SimpleNamespace(name="nt")), patch.object(lemon_invoice.sys, "executable", str(pyw)):
                self.assertEqual(lemon_invoice._cli_python_executable(), str(py))

    def test_dashboard_summary_defaults_to_asia_shanghai_today(self):
        from datetime import datetime, timezone

        # 2026-12-31 18:00 UTC == 2027-01-01 02:00 Asia/Shanghai
        class FakeDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                base = datetime(2026, 12, 31, 18, 0, 0, tzinfo=timezone.utc)
                return base.astimezone(tz) if tz is not None else base.replace(tzinfo=None)

        db = MagicMock()
        db.execute.return_value.scalars.return_value.all.return_value = []
        with patch.object(lemon_invoice, "datetime", FakeDatetime):
            res = lemon_invoice.get_dashboard_summary(db, entity_id=1, scope="month")
        self.assertEqual(res["date_from"], "2027-01-01")
        self.assertEqual(res["date_to"], "2027-01-31")
        self.assertEqual(res["trend"][-1]["period_ym"], "2027-01")


if __name__ == "__main__":
    unittest.main()
