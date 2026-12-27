from decimal import Decimal
from types import SimpleNamespace

import pytest
from app.core.errors import AppError
from app.modules.coffee.cost_correction import allocate_line_costs


def line(qty, amount):
    return SimpleNamespace(qty_received=Decimal(qty), line_cost_total=Decimal(amount))


def test_1000_to_980():
    result = allocate_line_costs([line("100", "1000")], Decimal("980.00"))
    assert result[0][1:] == (Decimal("9.800000"), Decimal("980.00"))
    assert Decimal("60") * result[0][1] == Decimal("588")
    assert Decimal("40") * result[0][1] == Decimal("392")


def test_proportional_split_preserves_zero_cost_lines():
    result = allocate_line_costs([line("10", "600"), line("5", "400"), line("1", "0")], Decimal("980"))
    assert [row[2] for row in result] == [Decimal("588"), Decimal("392"), Decimal("0")]
    assert sum(row[2] for row in result) == Decimal("980")


def test_no_positive_cost_is_rejected():
    with pytest.raises(AppError):
        allocate_line_costs([line("1", "0")], Decimal("980"))


# Reuse the isolated PostgreSQL fixture, never a live business database.
from test_coffee_purchase_receipts import pg_client  # noqa: F401
from test_data_rebuild import ctx  # noqa: F401
from app.modules.foundation.deps import get_current_user
from app.modules.ledger.models import Account, AccountingPeriod
from sqlalchemy import select, update
import secrets


def test_invoice_correction_updates_dispatched_sales_and_preserves_payment(ctx, pg_client):  # noqa: F811
    db, _, entity, actor = ctx
    c = pg_client
    c.app.dependency_overrides[get_current_user] = lambda: actor
    suffix = secrets.token_hex(3).upper()
    eid = entity.id
    for code, name, category in (("5401", "主营业务成本", "cost"), ("1405", "库存商品", "asset")):
        if not db.scalar(select(Account.id).where(Account.code == code)):
            db.add(Account(code=code, name=name, category=category, normal_side="debit"))
    db.commit()
    def post(path, data=None):
        r = c.post(path, json=data)
        assert r.status_code in (200, 201), r.text
        return r.json()
    post("/api/v1/ledger/periods", {"entity_id": eid, "period_ym": "2026-12"})
    wh = post("/api/v1/coffee/warehouses", {"entity_id": eid, "code": "COST-" + suffix, "name": "成本测试仓"})["id"]
    fin = post("/api/v1/coffee/items", {"entity_id": eid, "sku_code": "FIN-" + suffix, "name": "测试咖啡",
        "item_type": "finished", "uom_code": "pcs", "packaging_mode": "none", "logical_warehouse_id": wh})
    receipt = post("/api/v1/coffee/direct-goods-receipts", {
        "entity_id": eid, "warehouse_id": wh, "receipt_date": "2026-12-10",
        "source": {"platform_code": "pdd", "platform_order_no": "COST-" + suffix, "paid_amount": "1000.00"},
        "lines": [{"item_id": fin["id"], "qty_received": "100", "unit_cost": "10.00"}]})
    sid = receipt["purchase_source_id"]
    post(f"/api/v1/coffee/direct-goods-receipts/{receipt['id']}/confirm")
    so = post("/api/v1/coffee/sales-orders", {
        "entity_id": eid, "order_no": "SALE-" + suffix, "order_date": "2026-12-11", "ship_date": "2026-12-11",
        "lines": [{"sku_code": fin["sku_code"], "qty": "60", "actual_outbound_qty": "60", "unit_price": "15", "line_amount": "900"}]})
    post("/api/v1/coffee/sales-orders/dispatch", {
        "entity_id": eid, "warehouse_id": wh, "sales_order_ids": [so["id"]], "allow_negative": False})
    inv = post("/api/v1/treasury/invoices/input", {
        "entity_id": eid, "invoice_no": "COSTINV-" + suffix, "invoice_type": "数电普通发票",
        "issue_date": "2026-12-12", "counterparty_name": "测试采购商", "currency_code": "CNY", "exchange_rate": "1",
        "lines": [{"item_name": "咖啡", "tax_rate": "0", "amount_excl_tax": "980.00", "tax_amount": "0"}]})
    business_line = next(x["id"] for x in c.get("/api/v1/foundation/business-lines").json() if x["code"] == "coffee")
    a = c.put(f"/api/v1/business-bridge/finance/invoices/{inv['id']}/allocations", json={
        "version": 0, "reason": "测试采购成本", "splits": [{"business_line_id": business_line, "net": "980.00", "tax": "0"}]})
    assert a.status_code == 200, a.text
    post(f"/api/v1/coffee/purchase-sources/{sid}/finance-links", {
        "link_kind": "invoice", "target_id": inv["id"], "linked_amount": "980.00", "match_basis": "测试全额到票"})
    path = f"/api/v1/coffee/purchase-sources/{sid}/correct-cost"
    # Isolated fixture only: deliberately simulate a hard-closed period.
    db.execute(update(AccountingPeriod).where(AccountingPeriod.entity_id == eid,
        AccountingPeriod.period_ym == "2026-12").values(status="closed"))
    db.commit()
    payload = {"expected_purchase_amount": "1000.00", "expected_invoice_amount": "980.00"}
    blocked = c.post(path, json=payload)
    assert blocked.status_code == 409, blocked.text
    unchanged = c.get(f"/api/v1/coffee/purchase-sources/{sid}/finance-reconciliation").json()
    assert Decimal(unchanged["summary"]["purchase_cost_amount"]) == Decimal("1000")
    db.execute(update(AccountingPeriod).where(AccountingPeriod.entity_id == eid,
        AccountingPeriod.period_ym == "2026-12").values(status="open"))
    db.commit()
    result = post(path, payload)
    assert result["summary"]["invoice_status"] == "linked"
    assert Decimal(result["summary"]["purchase_cost_amount"]) == Decimal("980")
    source = c.get(f"/api/v1/coffee/purchase-sources/{sid}").json()
    assert Decimal(source["paid_amount"]) == Decimal("1000")
    sales = c.get(f"/api/v1/coffee/sales-orders?entity_id={eid}").json()
    sale = next(row for row in sales if row["id"] == so["id"])
    assert Decimal(sale["fifo_cost_total"]) == Decimal("588")
    assert Decimal(sale["gross_profit"]) == Decimal("312")
    assert Decimal(sale["dispatch"]["total_cogs_cost"]) == Decimal("588")
    lots = c.get(f"/api/v1/coffee/lots?entity_id={eid}").json()
    lot = next(row for row in lots if row["item_id"] == fin["id"])
    assert Decimal(lot["remaining_qty"]) == Decimal("40")
    assert Decimal(lot["unit_cost"]) == Decimal("9.8")
    journals = c.get(f"/api/v1/ledger/journals?entity_id={eid}").json()
    original = [j for j in journals if j["source_type"] == "sales_dispatch" and j["source_id"] == str(so["id"])]
    correction = [j for j in journals if j["source_type"] == "sales_cost_correction" and j["source_id"] == str(so["id"])]
    assert len(original) == len(correction) == 1
    assert Decimal(original[0]["total_base_debit"]) == Decimal("600")
    assert Decimal(correction[0]["total_base_debit"]) == Decimal("12")
    assert {ln["account_code"]: Decimal(ln["base_debit"]) - Decimal(ln["base_credit"]) for ln in correction[0]["lines"]} == {"1405": Decimal("12"), "5401": Decimal("-12")}
    assert c.post(path, json={"expected_purchase_amount": "1000.00", "expected_invoice_amount": "980.00"}).status_code == 409
    assert c.post(f"/api/v1/ledger/journals/{correction[0]['id']}/reverse", json={"reversal_date": "2026-12-12", "reason": "测试保护"}).status_code == 409


def test_consumable_invoice_correction_preserves_packaging_quantity(ctx, pg_client):  # noqa: F811
    db, _, entity, actor = ctx
    c = pg_client
    c.app.dependency_overrides[get_current_user] = lambda: actor
    suffix = secrets.token_hex(3).upper()
    eid = entity.id
    def post(path, data=None):
        r = c.post(path, json=data)
        assert r.status_code in (200, 201), r.text
        return r.json()
    post("/api/v1/ledger/periods", {"entity_id": eid, "period_ym": "2026-12"})
    wh = post("/api/v1/coffee/warehouses", {"entity_id": eid, "code": "PACK-" + suffix,
        "name": "耗材测试仓"})["id"]
    def item(kind, mode):
        return post("/api/v1/coffee/items", {"entity_id": eid, "sku_code": kind + "-" + suffix,
            "name": kind, "item_type": kind, "uom_code": "pcs", "packaging_mode": mode,
            "logical_warehouse_id": wh})
    con, fin = item("consumable", "none"), item("finished", "bom")
    post("/api/v1/coffee/packaging-boms", {"entity_id": eid, "finished_item_id": fin["id"],
        "consumable_item_id": con["id"], "qty_per_unit": "1"})
    def receipt(it, qty, unit, day):
        r = post("/api/v1/coffee/direct-goods-receipts", {"entity_id": eid, "warehouse_id": wh,
            "receipt_date": day, "source": {"platform_code": "pdd", "platform_order_no": it["sku_code"],
            "paid_amount": str(Decimal(qty) * Decimal(unit))}, "lines": [{"item_id": it["id"],
            "qty_received": qty, "unit_cost": unit}]})
        post(f"/api/v1/coffee/direct-goods-receipts/{r['id']}/confirm")
        return r
    source = receipt(con, "100", "10", "2026-12-10")
    finished_receipt = receipt(fin, "60", "20", "2026-12-11")
    sid = source["purchase_source_id"]
    inv = post("/api/v1/treasury/invoices/input", {"entity_id": eid, "invoice_no": "PACKINV-" + suffix,
        "invoice_type": "数电普通发票", "issue_date": "2026-12-12", "counterparty_name": "测试供应商",
        "currency_code": "CNY", "exchange_rate": "1", "lines": [{"item_name": "包装耗材",
        "tax_rate": "0", "amount_excl_tax": "980.00", "tax_amount": "0"}]})
    business_line = next(x["id"] for x in c.get("/api/v1/foundation/business-lines").json() if x["code"] == "coffee")
    a = c.put(f"/api/v1/business-bridge/finance/invoices/{inv['id']}/allocations", json={
        "version": 0, "reason": "测试耗材成本", "splits": [{"business_line_id": business_line, "net": "980.00", "tax": "0"}]})
    assert a.status_code == 200, a.text
    post(f"/api/v1/coffee/purchase-sources/{sid}/finance-links", {"link_kind": "invoice",
        "target_id": inv["id"], "linked_amount": "980.00", "match_basis": "测试全额到票"})
    result = post(f"/api/v1/coffee/purchase-sources/{sid}/correct-cost", {
        "expected_purchase_amount": "1000.00", "expected_invoice_amount": "980.00"})
    assert result["summary"]["invoice_status"] == "linked"
    lots = c.get(f"/api/v1/coffee/lots?entity_id={eid}").json()
    packaging = next(lot for lot in lots if lot["item_id"] == con["id"])
    finished = next(lot for lot in lots if lot["item_id"] == fin["id"])
    assert Decimal(packaging["remaining_qty"]) == Decimal("40")
    assert Decimal(packaging["unit_cost"]) == Decimal("9.8")
    assert Decimal(finished["remaining_qty"]) == Decimal("60")
    assert Decimal(finished["unit_cost"]) == Decimal("20")
    moves = c.get(f"/api/v1/coffee/inventory/movements?entity_id={eid}&item_id={con['id']}&movement_type=packaging_use").json()
    assert len(moves) == 1
    assert Decimal(moves[0]["qty_delta"]) == Decimal("-60")
    assert Decimal(moves[0]["total_cost"]) == Decimal("588")

    path = f"/api/v1/coffee/purchase-sources/{finished_receipt['purchase_source_id']}/correct-quantity"
    payload = {"receipt_id": finished_receipt["id"], "line_id": finished_receipt["lines"][0]["id"],
               "expected_qty": "60", "expected_amount": "1200", "qty": "120"}
    assert c.post(path, json=payload).status_code == 409
    payload["qty"] = "80"
    updated = post(path, payload)
    assert Decimal(updated["lines"][0]["unit_cost"]) == Decimal("15")
    assert c.post(path, json=payload).status_code == 409
    lots = c.get(f"/api/v1/coffee/lots?entity_id={eid}").json()
    assert {l["item_id"]: Decimal(l["remaining_qty"]) for l in lots if l["item_id"] in (fin["id"], con["id"])} == {
        fin["id"]: Decimal("80"), con["id"]: Decimal("20")}
    moves = c.get(f"/api/v1/coffee/inventory/movements?entity_id={eid}&item_id={con['id']}&movement_type=packaging_use").json()
    assert len(moves) == 1 and Decimal(moves[0]["total_cost"]) == 784


def test_draft_invoice_claim_and_reprice_before_receipt(ctx, pg_client):  # noqa: F811
    db, _, entity, actor = ctx
    c = pg_client
    c.app.dependency_overrides[get_current_user] = lambda: actor
    suffix = secrets.token_hex(3).upper()

    def post(path, data=None):
        response = c.post(path, json=data)
        assert response.status_code in (200, 201), response.text
        return response.json()

    eid = entity.id
    post("/api/v1/ledger/periods", {"entity_id": eid, "period_ym": "2026-12"})
    wh = post("/api/v1/coffee/warehouses", {"entity_id": eid, "code": "D-" + suffix, "name": "Draft"})["id"]
    item = post("/api/v1/coffee/items", {"entity_id": eid, "sku_code": "D-" + suffix,
        "name": "Test", "item_type": "consumable", "uom_code": "pcs", "packaging_mode": "none",
        "logical_warehouse_id": wh})
    receipt = post("/api/v1/coffee/direct-goods-receipts", {"entity_id": eid, "warehouse_id": wh,
        "receipt_date": "2026-12-10", "source": {"platform_code": "pdd", "platform_order_no": "D-" + suffix,
        "paid_amount": "1000.00"}, "lines": [{"item_id": item["id"], "qty_received": "100", "unit_cost": "10"}]})
    inv = post("/api/v1/treasury/invoices/input", {"entity_id": eid, "invoice_no": "DINV-" + suffix,
        "invoice_type": "数电普通发票", "issue_date": "2026-12-12", "counterparty_name": "Test",
        "currency_code": "CNY", "exchange_rate": "1",
        "lines": [{"item_name": "Test", "tax_rate": "0", "amount_excl_tax": "980.00", "tax_amount": "0"}]})
    line = next(x["id"] for x in c.get("/api/v1/foundation/business-lines").json() if x["code"] == "coffee")
    allocation = c.put(f"/api/v1/business-bridge/finance/invoices/{inv['id']}/allocations", json={
        "version": 0, "reason": "test", "splits": [{"business_line_id": line, "net": "980.00", "tax": "0"}]})
    assert allocation.status_code == 200, allocation.text
    inbox = c.get(f"/api/v1/business-bridge/project/inbox?entity_id={eid}&business_line_id={line}&direction=input").json()
    alloc = next(row["id"] for row in inbox if row["invoice_id"] == inv["id"])
    sid = receipt["purchase_source_id"]
    post("/api/v1/business-bridge/project/coffee-purchase-claims", {"entity_id": eid,
        "business_line_id": line, "allocation_id": alloc, "purchase_source_id": sid,
        "amount": "980.00", "reason": "test"})
    result = post(f"/api/v1/coffee/purchase-sources/{sid}/correct-cost", {
        "expected_purchase_amount": "1000.00", "expected_invoice_amount": "980.00"})
    assert Decimal(result["summary"]["purchase_cost_amount"]) == Decimal("980")
    posted = post(f"/api/v1/coffee/direct-goods-receipts/{receipt['id']}/confirm")
    assert Decimal(posted["lines"][0]["unit_cost"]) == Decimal("9.8")
    assert Decimal(c.get(f"/api/v1/coffee/purchase-sources/{sid}").json()["paid_amount"]) == Decimal("1000")
