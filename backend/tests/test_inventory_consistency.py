import secrets
from decimal import Decimal

import pytest

from test_coffee_purchase_receipts import _import_erp_via_service, _login, _setup_entity_wh_items, pg_client

API = "/api/v1/coffee"


@pytest.fixture
def stock(pg_client):
    _login(pg_client)
    ctx = _setup_entity_wh_items(pg_client, secrets.token_hex(3).upper())
    return pg_client, ctx["entity_id"], ctx["wh"]["id"], ctx["fin"]


def receive(stock, qty, price, day=8):
    c, eid, wh, it = stock
    result = c.post(API + "/direct-goods-receipts", json=dict(
        entity_id=eid, warehouse_id=wh, receipt_date=f"2026-12-{day:02d}",
        source=dict(platform_code="jd", platform_order_no=secrets.token_hex(6)),
        lines=[dict(item_id=it["id"], qty_received=str(qty), unit_cost=str(price))]))
    assert result.is_success, result.text
    uri = API + f"/direct-goods-receipts/{result.json()['id']}"
    confirm = c.post(uri + "/confirm")
    assert confirm.is_success, confirm.text
    return uri


def issue(stock, qty, day=10):
    c, eid, wh, it = stock
    result = c.post(API + "/inventory/issues", json=dict(entity_id=eid, warehouse_id=wh,
        issue_date=f"2026-12-{day:02d}", item_id=it["id"], qty=str(qty), reason_type="damage"))
    assert result.is_success, result.text
    return c.post(API + f"/inventory/issues/{result.json()['id']}/confirm")


def test_issue_and_sale_consume_same_fifo(stock):
    c, eid, wh, it = stock
    first = receive(stock, 2, 10)
    receive(stock, 5, 15, 9)
    assert issue(stock, 3).is_success
    lots = c.get(API + f"/lots?entity_id={eid}").json()
    assert [row["remaining_qty"] for row in lots] == ["0", "4"]
    movements = c.get(API + f"/movements?entity_id={eid}").json()
    assert movements[0]["total_cost"] == "35.00"
    assert c.post(first + "/reverse", json={"reason": "原批已出库"}).status_code == 409
    assert c.post(API + "/outbound", json=dict(entity_id=eid, warehouse_id=wh, item_id=it["id"],
        movement_date="2026-12-11", qty="5", allow_negative=False)).status_code == 409


def test_reversal_removes_original_lot(stock):
    c, eid, _, _ = stock
    url = receive(stock, 4, 10)
    res = c.post(url + "/reverse", json={"reason": "重复登记"})
    assert res.is_success, res.text
    assert res.json()["status"] == "draft"
    assert c.get(API + f"/lots?entity_id={eid}&only_remaining=true").json() == []
    # Already returned to draft; reversing a second time is rejected.
    second = c.post(url + "/reverse", json={"reason": "重复登记"})
    assert second.status_code == 409, second.text


def test_no_future_stock_and_stale_count(stock):
    c, eid, wh, it = stock
    receive(stock, 3, 10, 9)
    assert issue(stock, 1, 8).status_code == 409
    count = c.post(API + "/stocktakes", json=dict(entity_id=eid, warehouse_id=wh,
        stocktake_date="2026-12-11", lines=[dict(item_id=it["id"], actual_qty="5")]))
    assert count.is_success, count.text
    assert issue(stock, 1).is_success
    assert c.post(API + f"/stocktakes/{count.json()['id']}/confirm").status_code == 409


def test_imported_shipped_qty_and_repeat_dispatch(stock):
    c, eid, wh, it = stock
    receive(stock, 10, 3)
    key = secrets.token_hex(5)
    data = ("订单号,下单时间,出库日期,订单状态,货品编码,数量,实际出库数量,实付金额\n" +
            "".join(f"{key}-{i},2026-12-07,2026-12-10,已完成,{it['sku_code']},5,{q},50.00\n"
                    for i, q in enumerate((2, 0)))).encode("utf-8-sig")
    up = c.post("/api/v1/evidence/files/upload",
                data={"file_category": "sales_ledger", "entity_id": str(eid), "auto_process": "true"},
                files={"file": (key + ".csv", data, "text/csv")})
    batch = up.json()["file"]["processing"]["batch_id"]
    assert c.post(f"/api/v1/evidence/import-batches/{batch}/confirm-and-post",
                  json={"note": "出库核对", "acknowledge_warnings": True}).is_success
    sync = c.post(API + f"/sales-orders/sync-from-imports?entity_id={eid}")
    assert sync.json()["orders_created"] == 2, sync.text
    for expected in (1, 0):
        result = c.post(API + "/sales-orders/dispatch", json=dict(entity_id=eid, warehouse_id=wh, allow_negative=False))
        assert result.is_success, result.text
        assert result.json()["dispatched_count"] == expected
        if expected:
            assert result.json()["total_cogs_cost"] == "6.00"
            assert result.json()["dispatches"][0]["dispatch_date"] == "2026-12-10"
    rows = c.get(API + f"/sales-orders?entity_id={eid}").json()
    assert sorted(r["dispatch_status"] for r in rows) == ["partial", "pending"]
    assert sum(Decimal(r["actual_outbound_qty"]) for r in rows) == 2
    assert all(r["gross_profit"] is None for r in rows)
    filtered = c.get(API + f"/sales-orders?entity_id={eid}&dispatch_status=partial&limit=1").json()
    assert [r["order_no"] for r in filtered] == [key + "-0"]
    assert c.get(API + f"/lots?entity_id={eid}").json()[0]["remaining_qty"] == "8"

    def page(**params):
        response = c.get(API + "/sales-orders/page", params=dict(entity_id=eid, limit=1, **params))
        assert response.is_success, response.text
        return response.json()

    first = page()
    assert first["total"] == 2 and first["pendingCount"] == 1
    assert Decimal(first["summary"]["qty"]) == 10
    assert Decimal(first["summary"]["outbound"]) == 2
    assert first["items"] + page(offset=1)["items"] == rows
    assert page(search=it["sku_code"])["total"] == 2
    assert page(date_to="2020-01-01")["total"] == 0
    assert page(dispatch_status="partial")["items"] == filtered
    assert [r["order_no"] for r in page(selection=True)["pending"]] == [key + "-1"]


def test_direct_packaging_confirm_and_reversal(stock):
    c, eid, wh, _ = stock
    token = secrets.token_hex(4)
    factory = c.post(API + "/warehouses", json=dict(entity_id=eid, code="FAC" + token,
                     name="工厂耗材仓", warehouse_type="factory", is_sellable=False)).json()["id"]
    bag = c.post(API + "/items", json=dict(entity_id=eid, sku_code="BAG-" + token, name="工厂耗材袋",
                 item_type="consumable", uom_code="pcs", packaging_mode="none", logical_warehouse_id=factory)).json()
    bean = c.post(API + "/items", json=dict(entity_id=eid, sku_code=token, name="包装成品",
                  item_type="finished", uom_code="pcs", packaging_mode="bom", logical_warehouse_id=wh)).json()
    bom = c.post(API + "/packaging-boms", json=dict(entity_id=eid, finished_item_id=bean["id"],
                 consumable_item_id=bag["id"], qty_per_unit="2"))
    assert bom.is_success, bom.text
    receipt = c.post(API + "/direct-goods-receipts", json=dict(
        entity_id=eid, warehouse_id=wh, receipt_date="2026-12-09",
        source=dict(platform_code="jd", platform_order_no=token),
        lines=[dict(item_id=bean["id"], qty_received="2", unit_cost="5")])).json()
    url = API + f"/direct-goods-receipts/{receipt['id']}"
    assert c.post(url + "/confirm").status_code == 409
    assert c.get(API + f"/lots?entity_id={eid}").json() == []
    receive((c, eid, factory, bag), 10, 1)
    for _ in range(2):
        result = c.post(url + "/confirm", json={"packaging_warehouse_id": factory})
        assert result.is_success, result.text

    page = c.get(API + f"/packaging-receipts?entity_id={eid}&page_size=1").json()
    assert page["total"] == 1 and page["items"][0]["id"] == receipt["id"]
    assert c.get(API + f"/packaging-receipts?entity_id={eid}&page=2").json() == {"total": 1, "items": []}

    def balances():
        return {row["inventory_type"]: row["on_hand_qty"]
                for row in c.get(API + f"/inventory/balances?entity_id={eid}").json()}

    assert balances() == {"consumable": "6", "finished": "2"}
    assert c.get(API + f"/inventory/balances?entity_id={eid}&warehouse_id={factory}").json()[0]["on_hand_qty"] == "6"
    assert c.post(url + "/reverse", json={"reason": "包装数量录错"}).is_success
    assert balances() == {"consumable": "10", "finished": "0"}
    assert c.get(API + f"/lots?entity_id={eid}&only_remaining=true").json()[0]["remaining_qty"] == "10"


def test_duplicate_sku_lines_and_fifo_rounding(stock):
    c, eid, wh, it = stock
    receive(stock, 3, "0.333333")
    so = c.post(API + "/sales-orders", json=dict(
        entity_id=eid, order_no=secrets.token_hex(6), order_date="2026-12-09", ship_date="2026-12-09",
        lines=[dict(sku_code=it["sku_code"], qty="1", actual_outbound_qty="1", unit_price="2.00") for _ in range(3)]))
    assert so.is_success, so.text
    dispatch = c.post(API + "/sales-orders/dispatch", json=dict(entity_id=eid, warehouse_id=wh))
    assert dispatch.json()["total_cogs_cost"] == "1.00"
    order = c.get(API + f"/sales-orders?entity_id={eid}").json()[0]
    assert order["gross_profit"] == "5.00"
    assert [line["fifo_cost_total"] for line in order["lines"]] == ["0.33", "0.34", "0.33"]
    assert len({line["outbound_details"][0]["movement_no"] for line in order["lines"]}) == 3


def test_erp_invalid_and_atomic_confirm(stock):
    from app.core.errors import AppError

    c, eid, wh, it = stock
    token = secrets.token_hex(4)
    other = c.post(API + "/items", json=dict(entity_id=eid, sku_code=token, name="缺配方成品",
                   item_type="finished", uom_code="pcs", packaging_mode="bom", logical_warehouse_id=wh)).json()

    def build_csv(day):
        return ("申请单号,入库日期,货品编号,入库数量,采购总金额\n"
                f"{token}-1,2026-12-09,{it['sku_code']},2,3\n"
                f"{token}-2,{day},{other['sku_code']},3,6\n").encode("utf-8-sig")

    blocked = c.post(API + "/direct-goods-receipts/import", data={
        "entity_id": str(eid), "warehouse_id": str(wh), "dry_run": "true", "auto_confirm": "true"},
        files={"file": ("incoming.csv", build_csv("invalid"), "text/csv")})
    assert blocked.status_code == 409 and blocked.json()["code"] == "ORIGINAL_REQUIRED"

    with pytest.raises(AppError) as bad_date:
        _import_erp_via_service(
            c, entity_id=eid, warehouse_id=wh, raw_bytes=build_csv("invalid"),
            filename="incoming.csv", dry_run=True, auto_confirm=True,
        )
    assert bad_date.value.status_code == 400

    with pytest.raises(AppError) as missing_bom:
        _import_erp_via_service(
            c, entity_id=eid, warehouse_id=wh, raw_bytes=build_csv("2026-12-10"),
            filename="incoming.csv", dry_run=False, auto_confirm=True,
        )
    assert missing_bom.value.status_code == 409 and missing_bom.value.code == "PACKAGING_BOM_REQUIRED"
    assert c.get(API + f"/direct-goods-receipts?entity_id={eid}").json()["total"] == 0
    assert c.get(API + f"/lots?entity_id={eid}").json() == []


def test_legacy_backfill_cannot_post_without_dispatch_document(stock):
    import runpy
    from pathlib import Path

    c, eid, wh, it = stock
    receive(stock, 5, 3)
    result = c.post(API + "/sales-orders", json=dict(
        entity_id=eid, order_no=secrets.token_hex(6), order_date="2026-12-09",
        ship_date="2026-12-09",
        lines=[dict(sku_code=it["sku_code"], qty="2", actual_outbound_qty="2", unit_price="7")]))
    assert result.is_success
    module = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts/backfill_sales_outbound.py"))
    execute = module["main"]
    execute.__globals__["APPLY"] = True
    assert execute() == 2
    assert c.get(API + f"/lots?entity_id={eid}").json()[0]["remaining_qty"] == "5"
    for expected in (1, 0):
        dispatched = c.post(API + "/sales-orders/dispatch", json=dict(entity_id=eid, warehouse_id=wh))
        assert dispatched.is_success, dispatched.text
        assert dispatched.json()["dispatched_count"] == expected
    assert c.get(API + f"/lots?entity_id={eid}").json()[0]["remaining_qty"] == "3"


def test_receipt_journal_backfill_single_entity(stock):
    import runpy
    from pathlib import Path
    from contextlib import contextmanager
    from app.core.database import get_db

    c, eid, wh, it = stock
    name = secrets.token_hex(6)
    party = c.post("/api/v1/foundation/parties", json=dict(
        entity_id=eid, code=name, name=name, party_roles=["supplier"]))
    assert party.is_success, party.text
    draft = c.post(API + "/direct-goods-receipts", json=dict(entity_id=eid, warehouse_id=wh,
        receipt_date="2026-12-08", source=dict(platform_code="jd", platform_order_no=name, supplier_name=name),
        lines=[dict(item_id=it["id"], qty_received="2", unit_cost="7")]))
    url = API + f"/direct-goods-receipts/{draft.json()['id']}"
    assert c.post(url + "/confirm").is_success
    module = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts/backfill_receipt_journals.py"))
    execute = module["main"]
    execute.__globals__.update(APPLY=True, SessionLocal=contextmanager(c.app.dependency_overrides[get_db]))
    assert execute(eid) == 0
    assert execute(eid) == 0
    items = c.get(f"/api/v1/ledger/subledger-items?entity_id={eid}").json()
    assert [(i["party_id"], i["orig_amount"]) for i in items] == [(party.json()["id"], "14.00")]
    assert c.post(url + "/reverse", json={"reason": "已挂应付，不能单独冲销"}).status_code == 409
