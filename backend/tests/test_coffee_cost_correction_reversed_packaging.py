"""Invoice cost correction must ignore packaging consumption already reversed by return-to-draft."""
import secrets
from decimal import Decimal

from app.modules.foundation.deps import get_current_user
from test_coffee_purchase_receipts import pg_client  # noqa: F401  isolated PostgreSQL fixture
from test_data_rebuild import ctx  # noqa: F401


def test_consumable_correction_after_finished_receipt_was_reversed_and_reposted(ctx, pg_client):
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
    wh = post("/api/v1/coffee/warehouses", {"entity_id": eid, "code": "RV-" + suffix, "name": "reversed-pack"})["id"]

    def item(kind, mode):
        return post("/api/v1/coffee/items", {"entity_id": eid, "sku_code": kind + "-" + suffix, "name": kind,
                    "item_type": kind, "uom_code": "pcs", "packaging_mode": mode, "logical_warehouse_id": wh})

    con, fin = item("consumable", "none"), item("finished", "bom")
    post("/api/v1/coffee/packaging-boms", {"entity_id": eid, "finished_item_id": fin["id"],
                                           "consumable_item_id": con["id"], "qty_per_unit": "1"})

    def receipt(it, qty, unit, day):
        r = post("/api/v1/coffee/direct-goods-receipts", {
            "entity_id": eid, "warehouse_id": wh, "receipt_date": day,
            "source": {"platform_code": "pdd", "platform_order_no": it["sku_code"],
                       "paid_amount": str(Decimal(qty) * Decimal(unit))},
            "lines": [{"item_id": it["id"], "qty_received": qty, "unit_cost": unit}]})
        post(f"/api/v1/coffee/direct-goods-receipts/{r['id']}/confirm")
        return r

    source = receipt(con, "100", "10", "2026-12-10")
    finished = receipt(fin, "60", "20", "2026-12-11")
    # Return the finished receipt to draft (restores 60 consumables) and post it again.
    post(f"/api/v1/coffee/direct-goods-receipts/{finished['id']}/reverse", {"reason": "date fix"})
    post(f"/api/v1/coffee/direct-goods-receipts/{finished['id']}/confirm")

    sid = source["purchase_source_id"]
    inv = post("/api/v1/treasury/invoices/input", {
        "entity_id": eid, "invoice_no": "RVINV-" + suffix, "invoice_type": "数电普通发票",
        "issue_date": "2026-12-12", "counterparty_name": "supplier", "currency_code": "CNY",
        "exchange_rate": "1", "lines": [{"item_name": "pack", "tax_rate": "0",
                                          "amount_excl_tax": "980.00", "tax_amount": "0"}]})
    line = next(x["id"] for x in c.get("/api/v1/foundation/business-lines").json() if x["code"] == "coffee")
    a = c.put(f"/api/v1/business-bridge/finance/invoices/{inv['id']}/allocations", json={
        "version": 0, "reason": "test", "splits": [{"business_line_id": line, "net": "980.00", "tax": "0"}]})
    assert a.status_code == 200, a.text
    post(f"/api/v1/coffee/purchase-sources/{sid}/finance-links", {
        "link_kind": "invoice", "target_id": inv["id"], "linked_amount": "980.00", "match_basis": "test"})

    result = post(f"/api/v1/coffee/purchase-sources/{sid}/correct-cost", {
        "expected_purchase_amount": "1000.00", "expected_invoice_amount": "980.00"})
    assert Decimal(result["summary"]["purchase_cost_amount"]) == Decimal("980")
    lots = c.get(f"/api/v1/coffee/lots?entity_id={eid}").json()
    packaging = next(lot for lot in lots if lot["item_id"] == con["id"])
    assert Decimal(packaging["remaining_qty"]) == Decimal("40")
    assert Decimal(packaging["unit_cost"]) == Decimal("9.8")
