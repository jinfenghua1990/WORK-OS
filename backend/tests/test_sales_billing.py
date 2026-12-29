from decimal import Decimal
from datetime import date
from types import SimpleNamespace

import pytest

from app.core.errors import AppError
from app.modules.coffee.billing import plan, match_numbers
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


def test_match_numbers_categorizes_results():
    def mrow(i, order_no=None, web=None, **overrides):
        values = dict(
            id=i, order_no=order_no or f"ERP-{i}",
            raw_31_json={"网店订单号": web or f"{i:019d}", "销售渠道": "得物-店一"},
            platform="", shop_name="得物-店一", total_sales_amount=Decimal("12.34"),
            currency_code="CNY", dispatch_status="dispatched", order_status="已完成",
            order_date=date(2026, 1, 2),
        )
        values.update(overrides)
        return SimpleNamespace(**values)

    rows = [
        mrow(1),
        mrow(2),
        mrow(3),
        mrow(4, order_status="取消"),
        mrow(5, order_no="ERP-5A", web="AMBIG-0001"),
        mrow(6, order_no="ERP-5B", web="AMBIG-0001"),
    ]
    link_log = SimpleNamespace(after_snapshot={"order_id": 2, "state": "issued"})
    notes = [("INV-3", f"得物：{3:019d}")]

    class FakeScalars:
        def __init__(self, items): self.items = items
        def __iter__(self): return iter(self.items)

    class FakeDb:
        def __init__(self):
            self.scalar_calls = 0
        def scalars(self, stmt):
            self.scalar_calls += 1
            return FakeScalars(rows if self.scalar_calls == 1 else [link_log])
        def execute(self, stmt):
            return iter(notes)

    result = match_numbers(FakeDb(), 1, [
        "  ERP-1 ", "", "ERP-1", f"{1:019d}", "ERP-2", "ERP-3", "ERP-4",
        "AMBIG-0001", "MISSING-1",
    ])
    assert result["matched_count"] == 1
    assert result["matched_ids"] == [1]
    assert result["matched_amount"] == "12.34"
    assert result["matched"][0]["input_no"] == "ERP-1"
    assert result["matched"][0]["erp_no"] == "ERP-1"
    assert result["matched"][0]["web_no"] == f"{1:019d}"
    assert result["matched"][0]["amount"] == "12.34"
    assert result["matched"][0]["order_date"] == "2026-01-02"
    codes = {(s["input_no"], s["code"]) for s in result["skipped"]}
    assert ("ERP-2", "already_billed") in codes
    assert ("ERP-3", "remark_exists") in codes
    assert ("ERP-4", "ineligible") in codes
    assert ("AMBIG-0001", "ambiguous") in codes
    assert ("MISSING-1", "not_found") in codes
    assert result["input_count"] == 8
    assert result["unique_count"] == 7
    # one exact duplicate input + the same order matched by both ERP and web no
    assert result["duplicate_input_count"] == 2

    with pytest.raises(AppError):
        match_numbers(FakeDb(), 1, ["  ", ""])


def test_links_with_invoices_detects_remark_refs_and_live_issue_logs():
    from app.modules.coffee.billing import links_with_invoices

    r1 = row(1)
    r2 = row(2)
    r3 = row(3)
    r4 = row(4)
    r2.raw_31_json = {"网店订单号": "5127895692145020338", "销售渠道": "天猫-旗舰店"}
    r3.raw_31_json = {"网店订单号": "5127895692145020339", "销售渠道": "天猫-旗舰店"}

    batch_log = SimpleNamespace(after_snapshot={"order_id": 1, "state": "issued", "code": "INV-BATCH-1", "buyer": "批量客户"})
    live_log = SimpleNamespace(
        resource_id="LIVE-INV-99",
        after_snapshot={
            "entity_id": 1,
            "outcome": "submitted",
            "invoice_id": "LIVE-INV-99",
            "buyer": "快速开票客户",
            "remark": "天猫-旗舰店-单号：5127895692145020339",
        },
    )
    inv_rows = [
        (501, "26332000009999999999", "个人", "天猫-旗舰店-单号：5127895692145020338", []),
    ]

    class FakeDb:
        def __init__(self):
            self.scalar_calls = 0

        def scalars(self, stmt):
            self.scalar_calls += 1
            if self.scalar_calls == 1:
                return iter([batch_log])
            if self.scalar_calls == 2:
                return iter([r2, r3, r4])
            return iter([live_log])

        def execute(self, stmt):
            return iter(inv_rows)

    out = links_with_invoices(FakeDb(), 1, [1, 2, 3, 4])
    assert out[1]["state"] == "issued" and out[1]["code"] == "INV-BATCH-1"
    assert out[2]["state"] == "issued" and out[2]["code"] == "26332000009999999999" and out[2]["buyer"] == "个人"
    assert out[3]["state"] == "pending" and out[3]["invoice_id"] == "LIVE-INV-99"
    assert 4 not in out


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
