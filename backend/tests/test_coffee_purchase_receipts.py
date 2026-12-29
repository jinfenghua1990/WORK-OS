from __future__ import annotations

import secrets
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.database import build_engine, build_session_factory, get_db
from app.core.storage import LocalStorageBackend
from app.main import create_app
from app.modules.evidence.router import get_storage


@pytest.fixture()
def pg_client(tmp_path: Path):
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
            yield client
    finally:
        test_engine.dispose()


def _login(client: TestClient, username: str = "jinfenghua", password: str = "WorkOS2026!") -> None:
    res = client.post("/api/v1/foundation/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text


def _setup_entity_wh_items(client: TestClient, suffix: str) -> dict:
    ent = client.post(
        "/api/v1/foundation/entities",
        json={"code": f"C{suffix}", "name": f"咖啡主体-{suffix}", "taxpayer_type": "general", "base_currency": "CNY"},
    ).json()
    eid = ent["id"]
    client.post("/api/v1/ledger/periods", json={"entity_id": eid, "period_ym": "2026-12", "is_opening": False})
    wh = client.post(
        "/api/v1/coffee/warehouses",
        json={"entity_id": eid, "code": f"WH-{suffix}", "name": f"主仓-{suffix}", "warehouse_type": "owned", "is_sellable": True},
    ).json()
    it_fin = client.post(
        "/api/v1/coffee/items",
        json={"entity_id": eid, "sku_code": f"FIN-{suffix}", "name": "咖啡胶囊", "item_type": "finished", "uom_code": "pcs", "packaging_mode": "none", "logical_warehouse_id": wh["id"]},
    ).json()
    it_cons = client.post(
        "/api/v1/coffee/items",
        json={"entity_id": eid, "sku_code": f"CONS-{suffix}", "name": "咖啡包装箱", "item_type": "consumable", "uom_code": "pcs", "packaging_mode": "none", "logical_warehouse_id": wh["id"]},
    ).json()
    return {"entity_id": eid, "wh": wh, "fin": it_fin, "cons": it_cons}


def _import_erp_via_service(
    client: TestClient,
    *,
    entity_id: int,
    warehouse_id: int,
    raw_bytes: bytes,
    filename: str,
    dry_run: bool,
    auto_confirm: bool,
) -> dict:
    from contextlib import contextmanager
    from app.modules.coffee import receipt_service
    from app.modules.foundation.deps import CurrentUser

    me = client.get("/api/v1/foundation/auth/me").json()
    actor = CurrentUser(
        id=me["id"],
        username=me["username"],
        display_name=me.get("display_name") or me["username"],
        email=me.get("email"),
        roles=frozenset(me["roles"]),
        ip_address="127.0.0.1",
    )
    storage = client.app.dependency_overrides[get_storage]()
    with contextmanager(client.app.dependency_overrides[get_db])() as db:
        return receipt_service.import_erp_goods_receipts(
            db,
            entity_id=entity_id,
            warehouse_id=warehouse_id,
            raw_bytes=raw_bytes,
            filename=filename,
            dry_run=dry_run,
            auto_confirm=auto_confirm,
            actor=actor,
            storage=storage,
        )


def test_direct_receipt_sources_leading_zeros_mixed_types_and_idempotency(pg_client: TestClient) -> None:
    c = pg_client
    _login(c)
    sfx = secrets.token_hex(3).upper()
    ctx = _setup_entity_wh_items(c, sfx)
    eid = ctx["entity_id"]
    wh_id = ctx["wh"]["id"]

    # 1 & 2. Leading zeros preserved; different platforms with identical order_no do NOT merge
    order_no = f"00012345-{sfx}"
    r_pdd = c.post(
        "/api/v1/coffee/direct-goods-receipts",
        json={
            "entity_id": eid,
            "warehouse_id": wh_id,
            "receipt_date": "2026-12-10",
            "erp_receipt_no": f"ERP-{sfx}-01",
            "source": {"platform_code": "pdd", "platform_order_no": order_no, "paid_amount": "100.00"},
            "lines": [
                {"item_id": ctx["fin"]["id"], "qty_received": "5", "unit_cost": "10.00"},
                {"item_id": ctx["cons"]["id"], "qty_received": "10", "unit_cost": "1.50"},
            ],
        },
    )
    assert r_pdd.status_code == 200, r_pdd.text
    d1 = r_pdd.json()
    assert d1["status"] == "draft"
    assert d1["platform_order_no"] == order_no
    assert d1["erp_receipt_no"] == f"ERP-{sfx}-01"
    assert len(d1["lines"]) == 2

    # 5. Draft must NOT add inventory
    bals_before = c.get(f"/api/v1/coffee/inventory/balances?entity_id={eid}").json()
    assert bals_before == []

    # Same platform_order_no on 1688 creates a DISTINCT PurchaseSource
    r_1688 = c.post(
        "/api/v1/coffee/direct-goods-receipts",
        json={
            "entity_id": eid,
            "warehouse_id": wh_id,
            "receipt_date": "2026-12-10",
            "source": {"platform_code": "1688", "platform_order_no": order_no},
            "lines": [{"item_id": ctx["fin"]["id"], "qty_received": "1"}],
        },
    )
    assert r_1688.status_code == 200, r_1688.text
    assert r_1688.json()["purchase_source_id"] != d1["purchase_source_id"]

    # 3 & 7. Same platform + entity + order_no reuses PurchaseSource for split batch arrival
    r_pdd_b2 = c.post(
        "/api/v1/coffee/direct-goods-receipts",
        json={
            "entity_id": eid,
            "warehouse_id": wh_id,
            "receipt_date": "2026-12-11",
            "source": {"platform_code": "pdd", "platform_order_no": order_no},
            "lines": [{"item_id": ctx["fin"]["id"], "qty_received": "3"}],
        },
    )
    assert r_pdd_b2.status_code == 200
    assert r_pdd_b2.json()["purchase_source_id"] == d1["purchase_source_id"]

    # 8. Concurrent/repeated confirm must be idempotent
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(c.post, f"/api/v1/coffee/direct-goods-receipts/{d1['id']}/confirm") for _ in range(4)]
        results = [f.result() for f in futs]
    assert all(r.status_code == 200 and r.json()["status"] == "posted" for r in results)

    bals = c.get(f"/api/v1/coffee/inventory/balances?entity_id={eid}").json()
    by_type = {b["inventory_type"]: b["on_hand_qty"] for b in bals}
    assert by_type["finished"] == "5"
    assert by_type["consumable"] == "10"

    # 9. Search by ERP receipt no
    found = c.get(f"/api/v1/coffee/direct-goods-receipts?entity_id={eid}&erp_receipt_no=ERP-{sfx}-01").json()
    assert found["total"] == 1 and found["items"][0]["id"] == d1["id"]

    # 13. Posted receipt allows note metadata update, blocks structural edits; reverse restores 0 balance
    edit_note = c.patch(f"/api/v1/coffee/direct-goods-receipts/{d1['id']}", json={"note": "已入库补充备注"})
    assert edit_note.status_code == 200 and edit_note.json()["note"] == "已入库补充备注"
    edit_posted = c.patch(f"/api/v1/coffee/direct-goods-receipts/{d1['id']}", json={"receipt_date": "2026-12-12"})
    assert edit_posted.status_code == 409

    rev = c.post(f"/api/v1/coffee/direct-goods-receipts/{d1['id']}/reverse", json={"reason": "录错仓库冲销"})
    assert rev.status_code == 200, rev.text
    assert rev.json()["status"] == "draft"

    bals_after_rev = c.get(f"/api/v1/coffee/inventory/balances?entity_id={eid}").json()
    assert all(b["on_hand_qty"] == "0" for b in bals_after_rev)
    summary_url = f"/api/v1/coffee/inventory-summary?entity_id={eid}&period_ym=2026-12"
    totals = c.get(summary_url).json()["kpi"]
    assert totals["purchase_in_amt"] == totals["outbound_cost_amt"] == "0.00"
    assert all(b["in_qty"] == b["out_qty"] == "0" for b in bals_after_rev)
    pack = c.get(f"/api/v1/accountant-pack/overview?entity_id={eid}&year=2026&month=12").json()
    assert pack["warehouse_outbounds"] == []

    repost = c.post(f"/api/v1/coffee/direct-goods-receipts/{d1['id']}/confirm")
    assert repost.status_code == 200, repost.text
    totals = c.get(summary_url).json()["kpi"]
    assert totals["purchase_in_amt"] == totals["ending_inventory_amt"] == "65.00"
    assert totals["outbound_cost_amt"] == "0.00"
    activity = c.get(f"/api/v1/coffee/inventory/activity?entity_id={eid}").json()
    assert {r["item_id"]: float(r["in_qty"]) for r in activity} == {ctx["fin"]["id"]: 5, ctx["cons"]["id"]: 10}
    assert all(float(r["out_qty"]) == 0 for r in activity)



def test_validation_negative_stock_block_and_entity_isolation(pg_client: TestClient) -> None:
    c = pg_client
    _login(c)
    sfx = secrets.token_hex(3).upper()
    ctx = _setup_entity_wh_items(c, sfx)
    eid = ctx["entity_id"]
    wh_id = ctx["wh"]["id"]

    # 10. Reject invalid warehouse, invalid SKU, qty <= 0
    bad_qty = c.post(
        "/api/v1/coffee/direct-goods-receipts",
        json={
            "entity_id": eid,
            "warehouse_id": wh_id,
            "receipt_date": "2026-12-10",
            "source": {"platform_code": "taobao", "platform_order_no": f"TB-{sfx}"},
            "lines": [{"item_id": ctx["fin"]["id"], "qty_received": "0"}],
        },
    )
    assert bad_qty.status_code == 400

    bad_wh = c.post(
        "/api/v1/coffee/direct-goods-receipts",
        json={
            "entity_id": eid,
            "warehouse_id": 99999999,
            "receipt_date": "2026-12-10",
            "source": {"platform_code": "taobao", "platform_order_no": f"TB-{sfx}"},
            "lines": [{"item_id": ctx["fin"]["id"], "qty_received": "2"}],
        },
    )
    assert bad_wh.status_code == 400

    # Confirm 4 units in
    gr = c.post(
        "/api/v1/coffee/direct-goods-receipts",
        json={
            "entity_id": eid,
            "warehouse_id": wh_id,
            "receipt_date": "2026-12-10",
            "source": {"platform_code": "taobao", "platform_order_no": f"TB-{sfx}"},
            "lines": [{"item_id": ctx["fin"]["id"], "qty_received": "4"}],
        },
    ).json()
    assert c.post(f"/api/v1/coffee/direct-goods-receipts/{gr['id']}/confirm").status_code == 200

    # 12. Issue > available stock MUST be blocked
    iss_over = c.post(
        "/api/v1/coffee/inventory/issues",
        json={
            "entity_id": eid,
            "warehouse_id": wh_id,
            "item_id": ctx["fin"]["id"],
            "qty": "5",
            "issue_date": "2026-12-11",
            "reason_type": "sale",
        },
    ).json()
    conf_over = c.post(f"/api/v1/coffee/inventory/issues/{iss_over['id']}/confirm")
    assert conf_over.status_code == 409
    assert "库存不足" in conf_over.text

    # Valid issue of 3 units succeeds, leaving 1
    iss_ok = c.post(
        "/api/v1/coffee/inventory/issues",
        json={
            "entity_id": eid,
            "warehouse_id": wh_id,
            "item_id": ctx["fin"]["id"],
            "qty": "3",
            "issue_date": "2026-12-11",
            "reason_type": "sale",
        },
    ).json()
    assert c.post(f"/api/v1/coffee/inventory/issues/{iss_ok['id']}/confirm").status_code == 200
    # Idempotent confirm
    assert c.post(f"/api/v1/coffee/inventory/issues/{iss_ok['id']}/confirm").status_code == 200

    # 11. Cross-entity isolation
    ent2 = c.post(
        "/api/v1/foundation/entities",
        json={"code": f"E2{sfx}", "name": f"另一主体-{sfx}", "taxpayer_type": "general", "base_currency": "CNY"},
    ).json()
    cross = c.post(
        "/api/v1/coffee/direct-goods-receipts",
        json={
            "entity_id": ent2["id"],
            "warehouse_id": wh_id,
            "receipt_date": "2026-12-10",
            "source": {"platform_code": "jd", "platform_order_no": f"JD-{sfx}"},
            "lines": [{"item_id": ctx["fin"]["id"], "qty_received": "1"}],
        },
    )
    assert cross.status_code == 400


def test_finance_reconciliation_conservative_matching_manual_and_release(pg_client: TestClient) -> None:
    c = pg_client
    _login(c)
    sfx = secrets.token_hex(3).upper()
    ctx = _setup_entity_wh_items(c, sfx)
    eid = ctx["entity_id"]
    wh_id = ctx["wh"]["id"]
    order_no = f"PDD-{sfx}-8899"

    # 14–18. Unmatched receipt shows unlinked / unobtained / incomplete
    gr = c.post(
        "/api/v1/coffee/direct-goods-receipts",
        json={
            "entity_id": eid,
            "warehouse_id": wh_id,
            "receipt_date": "2026-12-10",
            "source": {"platform_code": "pdd", "platform_order_no": order_no, "order_date": "2026-12-09", "paid_at": "2026-12-09", "paid_amount": "200.00"},
            "lines": [{"item_id": ctx["fin"]["id"], "qty_received": "4"}],
        },
    ).json()
    src_id = gr["purchase_source_id"]
    recon0 = c.get(f"/api/v1/coffee/purchase-sources/{src_id}/finance-reconciliation").json()
    assert recon0["summary"]["personal_advance_status"] == "unlinked"
    assert recon0["summary"]["invoice_status"] == "unobtained"
    assert recon0["summary"]["payment_status"] == "unlinked"
    assert recon0["summary"]["personal_payment_status"] == "unknown"
    assert recon0["summary"]["overall_status"] == "incomplete"

    # Create real public treasury Input Invoice (120.00) + second Input Invoice (80.00)
    supp = c.post(
        "/api/v1/foundation/parties",
        json={"entity_id": eid, "code": f"SP-{sfx}", "name": f"咖啡供应商-{sfx}", "party_roles": ["supplier"]},
    ).json()
    emp = c.post(
        "/api/v1/foundation/parties",
        json={"entity_id": eid, "code": f"EMP-{sfx}", "name": f"采购员-{sfx}", "party_roles": ["employee"]},
    ).json()
    inv1 = c.post(
        "/api/v1/treasury/invoices/input",
        json={
            "entity_id": eid,
            "invoice_no": f"INV1-{sfx}",
            "invoice_type": "数电专票",
            "issue_date": "2026-12-10",
            "party_id": supp["id"],
            "counterparty_name": supp["name"],
            "currency_code": "CNY",
            "exchange_rate": "1",
            "remark": f"采购单 {order_no} 第一张发票",
            "lines": [{"item_name": "咖啡胶囊", "tax_rate": "0.13", "amount_excl_tax": "106.19", "tax_amount": "13.81"}],
        },
    )
    assert inv1.status_code == 200, inv1.text
    inv1_id = inv1.json()["id"]
    coffee_line = next(x["id"] for x in c.get("/api/v1/foundation/business-lines").json() if x["code"] == "coffee")
    def allocate_coffee(invoice_id, net, tax):
        result = c.put(f"/api/v1/business-bridge/finance/invoices/{invoice_id}/allocations", json={
            "version": 0, "reason": "测试会计分配", "splits": [{"business_line_id": coffee_line, "net": net, "tax": tax}]})
        assert result.status_code == 200, result.text
    allocate_coffee(inv1_id, "106.19", "13.81")

    # Create personal advance (draft -> pending_approval) referencing inv1 and order_no
    adv = c.post(
        "/api/v1/treasury/personal-advances",
        json={
            "entity_id": eid,
            "employee_party_id": emp["id"],
            "claim_date": "2026-12-10",
            "currency_code": "CNY",
            "memo": f"PDD 采购垫付 {order_no}",
            "submit_for_approval": True,
            "items": [{"invoice_id": inv1_id, "claim_mode": "expense", "amount": "120.00"}],
        },
    )
    assert adv.status_code == 200, adv.text

    # Refresh reconciliation: Level 1 exact match picks up personal advance + cascaded invoice!
    recon1 = c.post(f"/api/v1/coffee/purchase-sources/{src_id}/finance-reconciliation/refresh").json()
    assert recon1["summary"]["personal_advance_status"] == "linked"
    # 17. Personal advance pending_approval is NOT paid!
    assert recon1["summary"]["expense_status"] == "in_review"
    assert recon1["summary"]["payment_status"] == "unpaid"
    assert recon1["summary"]["personal_payment_status"] == "unpaid"
    # 19. Partial invoice (120 < 200) -> partial
    assert recon1["summary"]["invoice_status"] == "partial"

    # 19 & 22. Manual link + release with mandatory reason
    inv2 = c.post(
        "/api/v1/treasury/invoices/input",
        json={
            "entity_id": eid,
            "invoice_no": f"INV2-{sfx}",
            "invoice_type": "数电专票",
            "issue_date": "2026-12-10",
            "party_id": supp["id"],
            "counterparty_name": supp["name"],
            "currency_code": "CNY",
            "exchange_rate": "1",
            "remark": "第二张补票",
            "lines": [{"item_name": "咖啡胶囊", "tax_rate": "0.13", "amount_excl_tax": "70.80", "tax_amount": "9.20"}],
        },
    ).json()
    allocate_coffee(inv2["id"], "70.80", "9.20")
    url = f"/api/v1/coffee/purchase-sources/{src_id}/finance-links"
    ref = {"link_kind": "invoice", "target_id": inv2["id"], "reference_reason": "待核对原件"}
    saved = c.post(url, json=ref)
    assert saved.status_code == 200, saved.text
    assert saved.json()["status"] == "pending_confirm" and float(saved.json()["linked_amount"]) == 0
    after = c.get(f"/api/v1/coffee/purchase-sources/{src_id}/finance-reconciliation").json()
    assert after["summary"]["invoice_amount"] == recon1["summary"]["invoice_amount"]
    assert after["summary"]["pending_confirm_count"] == recon1["summary"]["pending_confirm_count"]
    lk2 = c.post(
        f"/api/v1/coffee/purchase-sources/{src_id}/finance-links",
        json={"link_kind": "invoice", "target_id": inv2["id"], "linked_amount": "80.00", "match_basis": "分批补开发票"},
    )
    assert lk2.status_code == 200, lk2.text
    assert lk2.json()["id"] == saved.json()["id"]
    assert c.post(url, json=ref).status_code == 409

    recon2 = c.get(f"/api/v1/coffee/purchase-sources/{src_id}/finance-reconciliation").json()
    assert recon2["summary"]["invoice_status"] == "linked"

    # Release link requires reason
    bad_rel = c.post(
        f"/api/v1/coffee/purchase-sources/{src_id}/finance-links/{lk2.json()['id']}/release",
        json={"reason": ""},
    )
    assert bad_rel.status_code == 422

    ok_rel = c.post(
        f"/api/v1/coffee/purchase-sources/{src_id}/finance-links/{lk2.json()['id']}/release",
        json={"reason": "关联错误需解除"},
    )
    assert ok_rel.status_code == 200


def test_erp_receipt_csv_import_and_dedup(pg_client: TestClient) -> None:
    c = pg_client
    _login(c)
    sfx = secrets.token_hex(3).upper()
    ctx = _setup_entity_wh_items(c, sfx)
    eid = ctx["entity_id"]
    wh_id = ctx["wh"]["id"]

    erp_csv = (
        "申请单号,入库类型,审核状态,往来单位,入库原因,创建时间,货品编号,货品名称,入库数量,关闭状态,货品入库状态,1688采购订单,采购总金额\n"
        f"RK-{sfx}-01,采购入库,已审核,河北鸿鲲食品有限公司,采购,2025-05-24 21:58:44,SKU-A-{sfx},意式香醇胶囊,31,未关闭,入库完成,4351563867957821020,0\n"
        f"RK-{sfx}-01,采购入库,已审核,河北鸿鲲食品有限公司,采购,2025-05-24 21:58:44,SKU-B-{sfx},卖咖啡的熊豆,100,未关闭,入库完成,4351563867957821020,1950\n"
        f"RK-{sfx}-02,采购入库,已审核,PDD临时采购,采购,2025-10-15 13:54:09,SKU-C-{sfx},百力滋礼盒,100,未关闭,入库完成,20260501001,1952\n"
    ).encode("utf-8-sig")

    # Direct HTTP upload must be blocked in favor of archived original workflow
    blocked = c.post(
        "/api/v1/coffee/direct-goods-receipts/import",
        data={"entity_id": str(eid), "warehouse_id": str(wh_id), "dry_run": "true", "auto_confirm": "true"},
        files={"file": (f"erp_{sfx}.csv", erp_csv, "text/csv")},
    )
    assert blocked.status_code == 409 and blocked.json()["code"] == "ORIGINAL_REQUIRED", blocked.text

    prev = _import_erp_via_service(
        c, entity_id=eid, warehouse_id=wh_id, raw_bytes=erp_csv, filename=f"erp_{sfx}.csv", dry_run=True, auto_confirm=True
    )
    assert prev["new_count"] == 2
    assert prev["duplicate_count"] == 0

    imp = _import_erp_via_service(
        c, entity_id=eid, warehouse_id=wh_id, raw_bytes=erp_csv, filename=f"erp_{sfx}.csv", dry_run=False, auto_confirm=True
    )
    assert imp["created"] == 2
    assert imp["confirmed"] == 2

    # Duplicate re-import must skip both
    imp2 = _import_erp_via_service(
        c, entity_id=eid, warehouse_id=wh_id, raw_bytes=erp_csv, filename=f"erp_{sfx}.csv", dry_run=False, auto_confirm=True
    )
    assert imp2["created"] == 0
    assert imp2["duplicate_count"] == 2

    # Verify inventory balances updated for auto-created SKUs
    bals = c.get(f"/api/v1/coffee/inventory/balances?entity_id={eid}").json()
    by_sku = {b["sku_code"]: b["on_hand_qty"] for b in bals}
    assert by_sku[f"SKU-A-{sfx}"] == "31"
    assert by_sku[f"SKU-B-{sfx}"] == "100"
    assert by_sku[f"SKU-C-{sfx}"] == "100"

def test_correct_posted_consumable_receipt_is_atomic(pg_client: TestClient) -> None:
    c = pg_client
    _login(c)
    ctx = _setup_entity_wh_items(c, secrets.token_hex(3).upper())
    eid, wid, item = ctx["entity_id"], ctx["wh"]["id"], ctx["cons"]["id"]
    source = {"platform_code": "taobao", "platform_order_no": "CORRECT-" + secrets.token_hex(6), "order_date": "2026-12-01"}
    payload = {"entity_id": eid, "warehouse_id": wid, "receipt_date": "2026-12-10", "source": source,
               "lines": [{"item_id": item, "inventory_type": "consumable", "qty_received": "10", "unit_cost": "2"}]}
    created = c.post("/api/v1/coffee/direct-goods-receipts", json=payload)
    assert created.status_code == 200, created.text
    rid = created.json()["id"]
    response = c.post(f"/api/v1/coffee/direct-goods-receipts/{rid}/confirm")
    assert response.status_code == 200, response.text
    correction = {**payload, "receipt_date": "2026-12-05", "lines": [{"item_id": item, "inventory_type": "consumable", "qty_received": "12", "unit_cost": "2"}]}
    response = c.post(f"/api/v1/coffee/direct-goods-receipts/{rid}/correct-consumable", json=correction)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "posted"
    assert response.json()["receipt_date"] == "2026-12-05"
    balances = c.get(f"/api/v1/coffee/inventory/balances?entity_id={eid}").json()
    assert float(next(b["on_hand_qty"] for b in balances if b["item_id"] == item)) == 12
    invalid = {**correction, "lines": [{"item_id": item, "inventory_type": "consumable", "qty_received": "0", "unit_cost": "2"}]}
    rejected = c.post(f"/api/v1/coffee/direct-goods-receipts/{rid}/correct-consumable", json=invalid)
    assert rejected.status_code == 400, rejected.text
    saved = c.get(f"/api/v1/coffee/direct-goods-receipts/{rid}").json()
    assert saved["status"] == "posted" and saved["receipt_date"] == "2026-12-05"
    balances = c.get(f"/api/v1/coffee/inventory/balances?entity_id={eid}").json()
    assert float(next(b["on_hand_qty"] for b in balances if b["item_id"] == item)) == 12

def test_split_draft_receipt_preserves_quantities_amount_and_source(pg_client: TestClient) -> None:
    c = pg_client
    _login(c)
    ctx = _setup_entity_wh_items(c, secrets.token_hex(3).upper())
    eid, wid, item = ctx["entity_id"], ctx["wh"]["id"], ctx["cons"]["id"]
    payload = {"entity_id": eid, "warehouse_id": wid, "receipt_date": "2026-12-10",
               "source": {"platform_code": "taobao", "platform_order_no": "SPLIT-" + secrets.token_hex(6)},
               "lines": [{"item_id": item, "inventory_type": "consumable", "qty_received": "10", "unit_cost": "2"}]}
    created = c.post("/api/v1/coffee/direct-goods-receipts", json=payload)
    assert created.status_code == 200, created.text
    original = created.json()
    line_id = original["lines"][0]["id"]
    for bad in ("0", "10", "11", "1.5"):
        response = c.post(f"/api/v1/coffee/direct-goods-receipts/{original['id']}/split", json={"lines": [{"line_id": line_id, "qty": bad, "expected_qty": "10"}]})
        assert response.status_code == 400, response.text
    response = c.post(f"/api/v1/coffee/direct-goods-receipts/{original['id']}/split", json={"lines": [{"line_id": line_id, "qty": "3", "expected_qty": "10"}]})
    assert response.status_code == 200, response.text
    rows = response.json()
    stale = c.post(f"/api/v1/coffee/direct-goods-receipts/{original['id']}/split", json={"lines": [{"line_id": line_id, "qty": "3", "expected_qty": "10"}]})
    assert stale.status_code == 409
    assert len(rows) == 2 and all(row["status"] == "draft" for row in rows)
    assert all(row["purchase_source_id"] == original["purchase_source_id"] for row in rows)
    assert sum(float(row["lines"][0]["qty_received"]) for row in rows) == 10
    assert sum(float(row["lines"][0]["line_cost_total"]) for row in rows) == 20
    assert c.get(f"/api/v1/coffee/inventory/balances?entity_id={eid}").json() == []
    posted = c.post(f"/api/v1/coffee/direct-goods-receipts/{rows[0]['id']}/confirm")
    assert posted.status_code == 200, posted.text
    blocked = c.post(f"/api/v1/coffee/direct-goods-receipts/{rows[0]['id']}/split", json={"lines": [{"line_id": rows[0]["lines"][0]["id"], "qty": "1", "expected_qty": rows[0]["lines"][0]["qty_received"]}]})
    assert blocked.status_code == 409
    other = c.post(f"/api/v1/coffee/direct-goods-receipts/{rows[1]['id']}/confirm")
    assert other.status_code == 200, other.text
    balances = c.get(f"/api/v1/coffee/inventory/balances?entity_id={eid}").json()
    assert float(next(b["on_hand_qty"] for b in balances if b["item_id"] == item)) == 10
