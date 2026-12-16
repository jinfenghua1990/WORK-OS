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


def test_proportional_split_and_zero_gift():
    result = allocate_line_costs([line("10", "600"), line("5", "400"), line("1", "0")], Decimal("980"))
    assert [row[2] for row in result] == [Decimal("588"), Decimal("392"), Decimal("0")]
    assert sum(row[2] for row in result) == Decimal("980")


def test_no_positive_cost_is_rejected():
    with pytest.raises(AppError):
        allocate_line_costs([line("1", "0")], Decimal("980"))


# Reuse the isolated PostgreSQL fixture, never a live business database.
from test_coffee_purchase_receipts import pg_client, _login, _setup_entity_wh_items
import secrets


def test_invoice_correction_updates_dispatched_sales_and_preserves_payment(pg_client):
    c = pg_client
    _login(c)
    suffix = secrets.token_hex(3).upper()
    ctx = _setup_entity_wh_items(c, suffix)
    eid, wh = ctx["entity_id"], ctx["wh"]["id"]
    fin = ctx["fin"]
    def post(path, data=None):
        r = c.post(path, json=data)
        assert r.status_code == 200, r.text
        return r.json()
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
    result = post(path, {"expected_purchase_amount": "1000.00", "expected_invoice_amount": "980.00"})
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
    assert c.post(path, json={"expected_purchase_amount": "1000.00", "expected_invoice_amount": "980.00"}).status_code == 409
