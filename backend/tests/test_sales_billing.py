from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.core.errors import AppError
from app.modules.coffee.billing import plan
from test_coffee_purchase_receipts import _login, _setup_entity_wh_items, pg_client as pg_client


def row(i, channel="得物-店一"):
    return SimpleNamespace(id=i, order_no=f"ERP-{i}", raw_31_json={"网店订单号": f"{i:019d}", "销售渠道": channel},
                           platform="", shop_name=channel, total_sales_amount=Decimal("12.34"),
                           currency_code="CNY", dispatch_status="dispatched", order_status="已完成")


def test_split_remark():
    rows = [row(i) for i in range(1, 81)]
    parts = plan(rows)
    assert len(parts) == 9
    assert [i for part in parts for i in part["ids"]] == list(range(1, 81))
    assert sum(Decimal(p["amount"]) for p in parts) == Decimal("987.20")
    for p in parts:
        assert p["used"] == len(p["remark"].encode()) <= 200
        assert p["remark"] == "得物：" + ",".join(f"{i:019d}" for i in p["ids"])
    assert len(plan(rows, separate=True)) == 80
    assert plan([row(1)], "a"*171)[0]["used"] == 200
    with pytest.raises(AppError):
        plan(rows, "a"*172)


def test_channel_isolation():
    orders = [row(1), row(2, "TB-店一"), row(3, "得物-店二"), row(4)]
    assert [p["ids"] for p in plan(orders)] == [[1, 4], [2], [3]]
    with pytest.raises(AppError):
        plan([row(5, "不明")])
    orders[0].platform = "淘宝"
    with pytest.raises(AppError):
        plan(orders)


def test_billing_selection(pg_client):
    from secrets import token_hex
    c = pg_client
    _login(c)
    ctx = _setup_entity_wh_items(c, token_hex(3).upper())
    eid = ctx["entity_id"]
    path = "/api/v1/coffee/sales-orders"
    ids = []
    numbers = [token_hex(8), token_hex(8)]
    for no, platform in zip(numbers, ["得物", "淘宝"]):
        response = c.post(path, json=dict(entity_id=eid, platform=platform, order_no=no, order_date="2026-01-01",
            lines=[dict(sku_code=ctx["fin"]["sku_code"], goods_name="咖啡", qty="1", unit_price="12", line_amount="12")]))
        assert response.is_success, response.text
        ids.append(response.json()["id"])
    res = c.post(path + "/invoice-plan", json=dict(entity_id=eid, ids=ids[:1], numbers=numbers))
    assert res.is_success, res.text
    assert [part["ids"] for part in res.json()] == [[ids[0]], [ids[1]]]
    assert c.post(path + "/invoice-plan", json=dict(entity_id=eid, numbers=["missing"])).status_code == 422

    from contextlib import contextmanager

    from app.core.database import get_db
    from app.modules.coffee import billing

    with contextmanager(c.app.dependency_overrides[get_db])() as db:
        order = db.get(billing.Order, ids[0])
        actor = SimpleNamespace(id=order.created_by, username="billing-test", ip_address=None)
        invoice = dict(buyer={"name": "测试"}, totalAmountWithTax=12)
        part = res.json()[0]
        req = dict(sales_order_ids=ids, remark=part["remark"], sales_channel=part["channel"])
        with pytest.raises(AppError):
            billing.reserve(db, eid, actor, req, invoice, "test")
        req["sales_order_ids"] = ids[:1]
        billing.reserve(db, eid, actor, req, invoice, "test")
        db.commit()
        with pytest.raises(AppError):
            billing.reserve(db, eid, actor, req, invoice, "second")
        billing.update(db, actor, eid, ids[:1], "test", "issued", "remote", "20261234")
        db.commit()
    linked = c.get(path + "/by-invoice", params=dict(entity_id=eid, code="20261234"))
    assert [r["order_id"] for r in linked.json()] == ids[:1]
