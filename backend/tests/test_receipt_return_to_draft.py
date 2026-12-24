from decimal import Decimal
import secrets

from app.modules.foundation.deps import get_current_user
from test_coffee_purchase_receipts import pg_client
from test_data_rebuild import ctx


def test_return_and_reconfirm_preserves_invoice_and_consumes_packaging_once(ctx, pg_client):
    _, _, entity, actor = ctx
    client = pg_client
    client.app.dependency_overrides[get_current_user] = lambda: actor
    suffix = secrets.token_hex(4)

    def post(path, data=None):
        response = client.post(path, json=data)
        assert response.status_code in (200, 201), response.text
        return response.json()

    eid = entity.id
    post("/api/v1/ledger/periods", {"entity_id": eid, "period_ym": "2026-12"})
    wh = post("/api/v1/coffee/warehouses", {"entity_id": eid, "code": "RT-" + suffix, "name": "退回测试仓"})["id"]

    def item(kind, mode):
        return post("/api/v1/coffee/items", {"entity_id": eid, "sku_code": kind + suffix,
            "name": kind, "item_type": kind, "uom_code": "pcs", "packaging_mode": mode,
            "logical_warehouse_id": wh})

    consumable, finished = item("consumable", "none"), item("finished", "bom")
    post("/api/v1/coffee/packaging-boms", {"entity_id": eid, "finished_item_id": finished["id"],
        "consumable_item_id": consumable["id"], "qty_per_unit": "1"})

    def receipt(it, qty, cost):
        return post("/api/v1/coffee/direct-goods-receipts", {"entity_id": eid, "warehouse_id": wh,
            "receipt_date": "2026-12-10", "source": {"platform_code": "pdd",
            "platform_order_no": it["sku_code"], "paid_amount": str(Decimal(qty) * Decimal(cost))},
            "lines": [{"item_id": it["id"], "qty_received": qty, "unit_cost": cost}]})

    supply = receipt(consumable, "100", "1")
    post(f"/api/v1/coffee/direct-goods-receipts/{supply['id']}/confirm")
    document = receipt(finished, "10", "20")
    rid, sid = document["id"], document["purchase_source_id"]
    post(f"/api/v1/coffee/direct-goods-receipts/{rid}/confirm")

    inv = post("/api/v1/treasury/invoices/input", {"entity_id": eid, "invoice_no": "RT-" + suffix,
        "invoice_type": "数电普通发票", "issue_date": "2026-12-12", "counterparty_name": "测试供应商",
        "currency_code": "CNY", "exchange_rate": "1", "lines": [{"item_name": "商品",
        "tax_rate": "0", "amount_excl_tax": "198.00", "tax_amount": "0"}]})
    business_line = next(x["id"] for x in client.get("/api/v1/foundation/business-lines").json() if x["code"] == "coffee")
    allocation = client.put(f"/api/v1/business-bridge/finance/invoices/{inv['id']}/allocations", json={
        "version": 0, "reason": "退回测试", "splits": [{"business_line_id": business_line, "net": "198.00", "tax": "0"}]})
    assert allocation.status_code == 200, allocation.text
    link = post(f"/api/v1/coffee/purchase-sources/{sid}/finance-links", {"link_kind": "invoice",
        "target_id": inv["id"], "linked_amount": "198.00", "match_basis": "退回测试"})

    def balances():
        rows = client.get(f"/api/v1/coffee/inventory/balances?entity_id={eid}").json()
        return {r["item_id"]: Decimal(r["on_hand_qty"]) for r in rows}

    for _ in range(2):
        assert balances()[finished["id"]] == 10
        assert balances()[consumable["id"]] == 90
        result = post(f"/api/v1/coffee/direct-goods-receipts/{rid}/return-to-draft", {"reason": "重新确认入库"})
        assert result["id"] == rid and result["status"] == "draft"
        assert result["purchase_source_id"] == sid
        assert balances().get(finished["id"], 0) == 0
        assert balances()[consumable["id"]] == 100
        reversals = client.get(f"/api/v1/coffee/inventory/movements?entity_id={eid}&receipt_id={rid}&movement_type=reversal").json()
        assert reversals and all(row["movement_date"] == "2026-12-10" for row in reversals)
        assert post(f"/api/v1/coffee/direct-goods-receipts/{rid}/confirm")["status"] == "posted"

    recon = client.get(f"/api/v1/coffee/purchase-sources/{sid}/finance-reconciliation").json()
    assert any(row["id"] == link["id"] and row["status"] != "released" for row in recon["links"])
    assert balances()[finished["id"]] == 10
    assert balances()[consumable["id"]] == 90
    post(f"/api/v1/coffee/purchase-sources/{sid}/correct-cost", {
        "expected_purchase_amount": "200.00", "expected_invoice_amount": "198.00"})
    assert balances()[finished["id"]] == 10
    assert balances()[consumable["id"]] == 90


def test_return_rejects_consumed_receipt_without_changing_state(ctx, pg_client):
    _, _, entity, actor = ctx
    client = pg_client
    client.app.dependency_overrides[get_current_user] = lambda: actor
    suffix = secrets.token_hex(4)
    def post(path, data=None):
        response = client.post(path, json=data)
        assert response.status_code in (200, 201), response.text
        return response.json()
    eid = entity.id
    post("/api/v1/ledger/periods", {"entity_id": eid, "period_ym": "2026-12"})
    wh = post("/api/v1/coffee/warehouses", {"entity_id": eid, "code": "RU-" + suffix, "name": "消耗测试仓"})["id"]
    item = post("/api/v1/coffee/items", {"entity_id": eid, "sku_code": "RU-" + suffix, "name": "商品",
        "item_type": "finished", "uom_code": "pcs", "packaging_mode": "none", "logical_warehouse_id": wh})
    receipt = post("/api/v1/coffee/direct-goods-receipts", {"entity_id": eid, "warehouse_id": wh,
        "receipt_date": "2026-12-10", "source": {"platform_code": "pdd", "platform_order_no": suffix},
        "lines": [{"item_id": item["id"], "qty_received": "10", "unit_cost": "2"}]})
    rid = receipt["id"]
    post(f"/api/v1/coffee/direct-goods-receipts/{rid}/confirm")
    issue = post("/api/v1/coffee/inventory/issues", {"entity_id": eid, "warehouse_id": wh, "item_id": item["id"],
        "inventory_type": "finished", "qty": "1", "issue_date": "2026-12-11", "reason_type": "other"})
    post(f"/api/v1/coffee/inventory/issues/{issue['id']}/confirm")
    failed = client.post(f"/api/v1/coffee/direct-goods-receipts/{rid}/return-to-draft", json={"reason": "退回"})
    assert failed.status_code == 409, failed.text
    assert client.get(f"/api/v1/coffee/direct-goods-receipts/{rid}").json()["status"] == "posted"


def test_batch_rolls_back_every_receipt_if_any_lot_was_consumed(ctx, pg_client):
    _, _, entity, actor = ctx
    client = pg_client
    client.app.dependency_overrides[get_current_user] = lambda: actor
    suffix = secrets.token_hex(4)
    def post(path, data=None):
        response = client.post(path, json=data)
        assert response.status_code in (200, 201), response.text
        return response.json()
    eid = entity.id
    post("/api/v1/ledger/periods", {"entity_id": eid, "period_ym": "2026-12"})
    wh = post("/api/v1/coffee/warehouses", {"entity_id": eid, "code": "RB-" + suffix, "name": "批量退回测试仓"})["id"]
    receipts = []
    for index in range(2):
        code = f"RB-{suffix}-{index}"
        item = post("/api/v1/coffee/items", {"entity_id": eid, "sku_code": code, "name": code,
            "item_type": "finished", "uom_code": "pcs", "packaging_mode": "none", "logical_warehouse_id": wh})
        receipt = post("/api/v1/coffee/direct-goods-receipts", {"entity_id": eid, "warehouse_id": wh,
            "receipt_date": "2026-12-10", "source": {"platform_code": "pdd", "platform_order_no": code},
            "lines": [{"item_id": item["id"], "qty_received": "10", "unit_cost": "2"}]})
        post(f"/api/v1/coffee/direct-goods-receipts/{receipt['id']}/confirm")
        receipts.append((receipt, item))
    second, item = receipts[1]
    issue = post("/api/v1/coffee/inventory/issues", {"entity_id": eid, "warehouse_id": wh, "item_id": item["id"],
        "inventory_type": "finished", "qty": "1", "issue_date": "2026-12-11", "reason_type": "other"})
    post(f"/api/v1/coffee/inventory/issues/{issue['id']}/confirm")
    ids = [receipt["id"] for receipt, _ in receipts]
    failed = client.post("/api/v1/coffee/direct-goods-receipts/return-to-draft-batch", json={
        "reason": "批量退回", "receipt_ids": ids})
    assert failed.status_code == 409, failed.text
    for receipt, _ in receipts:
        assert client.get(f"/api/v1/coffee/direct-goods-receipts/{receipt['id']}").json()["status"] == "posted"
    balances = client.get(f"/api/v1/coffee/inventory/balances?entity_id={eid}").json()
    by_item = {row["item_id"]: Decimal(row["on_hand_qty"]) for row in balances}
    assert by_item[receipts[0][1]["id"]] == 10
    assert by_item[item["id"]] == 9
    success = post("/api/v1/coffee/direct-goods-receipts/return-to-draft-batch", {
        "reason": "批量退回", "receipt_ids": [receipts[0][0]["id"]]})
    assert len(success) == 1 and success[0]["status"] == "draft"
    assert client.get(f"/api/v1/coffee/direct-goods-receipts/{second['id']}").json()["status"] == "posted"


def test_invoice_register_tracks_partial_full_and_released_coffee_links(ctx, pg_client):
    _, _, entity, actor = ctx
    client = pg_client
    client.app.dependency_overrides[get_current_user] = lambda: actor
    suffix = secrets.token_hex(4)
    def post(path, data=None):
        response = client.post(path, json=data)
        assert response.status_code in (200, 201), response.text
        return response.json()
    eid = entity.id
    post("/api/v1/ledger/periods", {"entity_id": eid, "period_ym": "2026-12"})
    wh = post("/api/v1/coffee/warehouses", {"entity_id": eid, "code": "IV-" + suffix, "name": "发票测试仓"})["id"]
    item = post("/api/v1/coffee/items", {"entity_id": eid, "sku_code": "IV-" + suffix,
        "name": "包装材料", "item_type": "consumable", "uom_code": "pcs", "packaging_mode": "none",
        "logical_warehouse_id": wh})
    sources = []
    for index in range(2):
        receipt = post("/api/v1/coffee/direct-goods-receipts", {"entity_id": eid, "warehouse_id": wh,
            "receipt_date": "2026-12-10", "source": {"platform_code": "pdd",
            "platform_order_no": f"IV-{suffix}-{index}"},
            "lines": [{"item_id": item["id"], "qty_received": "10", "unit_cost": "10"}]})
        post(f"/api/v1/coffee/direct-goods-receipts/{receipt['id']}/confirm")
        sources.append(receipt["purchase_source_id"])
    number = "IV-" + suffix
    inv = post("/api/v1/treasury/invoices/input", {"entity_id": eid, "invoice_no": number,
        "invoice_type": "数电普通发票", "issue_date": "2026-12-12", "counterparty_name": "测试供应商",
        "currency_code": "CNY", "exchange_rate": "1", "lines": [{"item_name": "材料",
        "tax_rate": "0", "amount_excl_tax": "200.00", "tax_amount": "0"}]})
    business_line = next(x["id"] for x in client.get("/api/v1/foundation/business-lines").json() if x["code"] == "coffee")
    allocation = client.put(f"/api/v1/business-bridge/finance/invoices/{inv['id']}/allocations", json={
        "version": 0, "reason": "采购关联测试", "splits": [{"business_line_id": business_line, "net": "200.00", "tax": "0"}]})
    assert allocation.status_code == 200, allocation.text
    def register_row():
        response = client.get("/api/v1/treasury/invoice-register/input", params={"entity_id": eid, "search": number})
        assert response.status_code == 200, response.text
        return next(row for row in response.json()["items"] if row["id"] == inv["id"])
    before = register_row()
    assert before["project_claim_status"] == "available"
    assert Decimal(before["coffee_linked_amount"]) == 0
    assert before["coffee_order_links"] == []
    link = post(f"/api/v1/coffee/purchase-sources/{sources[0]}/finance-links", {"link_kind": "invoice",
        "target_id": inv["id"], "linked_amount": "100.00", "match_basis": "采购关联测试"})
    partial = register_row()
    assert partial["project_claim_status"] == "available"
    assert Decimal(partial["coffee_linked_amount"]) == 100
    assert Decimal(partial["coffee_available_amount"]) == 100
    assert len(partial["coffee_order_links"]) == 1
    assert partial["coffee_order_links"][0]["source_id"] == sources[0]
    assert Decimal(partial["coffee_order_links"][0]["amount"]) == 100
    post(f"/api/v1/coffee/purchase-sources/{sources[1]}/finance-links", {"link_kind": "invoice",
        "target_id": inv["id"], "linked_amount": "100.00", "match_basis": "采购关联测试"})
    claimed = register_row()
    assert claimed["project_claim_status"] == "claimed"
    assert Decimal(claimed["coffee_linked_amount"]) == 200
    assert Decimal(claimed["coffee_available_amount"]) == 0
    assert {link["source_id"] for link in claimed["coffee_order_links"]} == set(sources)
    post(f"/api/v1/coffee/purchase-sources/{sources[0]}/finance-links/{link['id']}/release", {"reason": "解除测试"})
    released = register_row()
    assert released["project_claim_status"] == "available"
    assert Decimal(released["coffee_linked_amount"]) == 100
    assert Decimal(released["coffee_available_amount"]) == 100
    assert [link["source_id"] for link in released["coffee_order_links"]] == [sources[1]]
