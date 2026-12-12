from __future__ import annotations

import secrets
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.database import build_engine, build_session_factory, get_db
from app.core.storage import LocalStorageBackend
from app.main import create_app
from app.modules.evidence.router import get_storage


@pytest.fixture()
def stage5_client(tmp_path: Path):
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


def _login(client: TestClient, username: str, password: str = "WorkOS2026!") -> dict:
    res = client.post("/api/v1/foundation/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return res.json()


def test_stage5_31col_sales_ledger_dedup_status_filter_and_po_cost_dispatch(stage5_client: TestClient) -> None:
    client = stage5_client
    suffix = secrets.token_hex(3).upper()

    _login(client, "jinfenghua")
    ent = client.post(
        "/api/v1/foundation/entities",
        json={"code": f"L5E{suffix}", "name": f"L5销售主体-{suffix}", "taxpayer_type": "general", "base_currency": "CNY"},
    ).json()
    entity_id = ent["id"]

    supp = client.post(
        "/api/v1/foundation/parties",
        json={"entity_id": entity_id, "code": f"S5{suffix}", "name": f"烘焙商-{suffix}", "party_roles": ["supplier"]},
    ).json()

    assert client.post("/api/v1/ledger/periods", json={"entity_id": entity_id, "period_ym": "2026-02", "is_opening": False}).status_code == 201

    wh = client.post(
        "/api/v1/coffee/warehouses",
        json={"entity_id": entity_id, "code": f"W5-{suffix}", "name": f"电商仓-{suffix}", "warehouse_type": "b2c", "is_sellable": True},
    ).json()

    sku_code = f"ESP-{suffix}"
    item = client.post(
        "/api/v1/coffee/items",
        json={
            "entity_id": entity_id,
            "sku_code": sku_code,
            "name": "意式浓缩豆",
            "item_type": "finished",
            "uom_code": "pcs",
            "packaging_mode": "none",
            "latest_purchase_unit_cost": "0",
            "safety_stock_qty": "10",
        },
    ).json()

    # Purchase 10 units @ 30.000000 -> receive into warehouse
    po = client.post(
        "/api/v1/coffee/purchase-orders",
        json={
            "entity_id": entity_id,
            "supplier_party_id": supp["id"],
            "order_date": "2026-02-01",
            "currency_code": "CNY",
            "lines": [{"item_id": item["id"], "qty_ordered": "10", "unit_price_excl_tax": "30.000000", "tax_rate": "0.130000"}],
        },
    ).json()
    draft = client.post(
        "/api/v1/coffee/goods-receipts",
        json={
            "entity_id": entity_id,
            "po_id": po["id"],
            "warehouse_id": wh["id"],
            "receipt_date": "2026-02-02",
            "lines": [{"po_line_id": po["lines"][0]["id"], "qty_received": "10"}],
        },
    )
    assert draft.status_code == 200, draft.text
    posted = client.post(f"/api/v1/coffee/goods-receipts/{draft.json()['id']}/confirm")
    assert posted.status_code == 200, posted.text

    # 1. Import 31-col Sales Ledger CSV with bogus external '货品成本=999.00' (MUST BE IGNORED!)
    # Includes: 已完成 (6), 发货在途 (6 -> triggers -2 negative stock), 已取消 (50 -> MUST BE SKIPPED)
    sales_csv = (
        "订单号,下单时间,平台,店铺,订单状态,货品编码,货品名称,数量,实付金额,货品成本\n"
        f"SO-{suffix}-01,2026-02-10,天猫,咖啡旗舰店,已完成,{sku_code},意式浓缩豆,6,300.00,999.00\n"
        f"SO-{suffix}-02,2026-02-11,京东,咖啡自营店,发货在途,{sku_code},意式浓缩豆,6,300.00,888.00\n"
        f"SO-{suffix}-03,2026-02-12,天猫,咖啡旗舰店,已取消,{sku_code},意式浓缩豆,50,2500.00,777.00\n"
    ).encode("utf-8-sig")

    up = client.post(
        "/api/v1/evidence/files/upload",
        data={"file_category": "sales_ledger", "entity_id": str(entity_id), "auto_process": "true"},
        files={"file": (f"销售单明细账_{suffix}.csv", sales_csv, "text/csv")},
    )
    assert up.status_code == 201, up.text
    batch_id = up.json()["file"]["processing"]["batch_id"]
    assert (
        client.post(
            f"/api/v1/evidence/import-batches/{batch_id}/confirm-and-post",
            json={"note": "确认31列销售明细账", "acknowledge_warnings": True},
        ).status_code
        == 200
    )

    sync1 = client.post(f"/api/v1/coffee/sales-orders/sync-from-imports?entity_id={entity_id}")
    assert sync1.status_code == 200, sync1.text
    assert sync1.json()["orders_created"] == 3
    assert sync1.json()["orders_skipped_cancelled"] == 1

    # Duplicate sync MUST be idempotent
    sync2 = client.post(f"/api/v1/coffee/sales-orders/sync-from-imports?entity_id={entity_id}")
    assert sync2.status_code == 200
    assert sync2.json()["orders_created"] == 0
    assert sync2.json()["orders_skipped_duplicate"] == 3

    # Duplicate manual order MUST be blocked
    dup_so = client.post(
        "/api/v1/coffee/sales-orders",
        json={
            "entity_id": entity_id,
            "order_no": f"SO-{suffix}-01",
            "order_status": "已完成",
            "order_date": "2026-02-10",
            "lines": [{"sku_code": sku_code, "qty": "1", "unit_price": "50.00", "line_amount": "50.00"}],
        },
    )
    assert dup_so.status_code == 409

    # 2. Dispatch valid orders -> ONLY 2 orders (6 + 6 = 12 pcs) dispatch; cancelled order (50 pcs) skipped!
    # Cost MUST be 12 * 30.00 = 360.00 (NOT 999 / 888 from CSV!), and stock becomes -2 (negative outbound allowed)
    url = "/api/v1/coffee/sales-orders/dispatch"
    base = {"entity_id": entity_id, "warehouse_id": wh["id"], "allow_negative": True}
    assert client.post(url, json=base).json()["code"] == "SALES_DISPATCH_ORDER_SELECTION_REQUIRED"
    before = client.get(f"/api/v1/coffee/sales-orders?entity_id={entity_id}").json()
    selected = [o["id"] for o in before if o["dispatch_status"] != "skipped_cancelled"]
    assert client.post(url, json={**base, "sales_order_ids": selected}).json()["code"] == "SALES_DISPATCH_FULL_QUANTITY_REQUIRED"
    assert client.post(url, json={**base, "sales_order_ids": selected, "confirm_full_quantities": True}).json()["code"] == "SALES_DISPATCH_DATE_REQUIRED"
    disp = client.post(url, json={**base, "sales_order_ids": selected,
        "confirm_full_quantities": True, "dispatch_date": "2026-02-11"})
    assert disp.status_code == 200, disp.text
    d_data = disp.json()
    assert d_data["dispatched_count"] == 2
    assert d_data["skipped_count"] == 0
    assert d_data["total_cogs_cost"] == "360.00"
    assert d_data["negative_stock_orders"] == 1

    # Explicitly attempting to dispatch the cancelled order MUST skip it (0 dispatched, 1 skipped)
    all_orders = client.get(f"/api/v1/coffee/sales-orders?entity_id={entity_id}").json()
    cancelled_id = next(o["id"] for o in all_orders if o["dispatch_status"] == "skipped_cancelled")
    disp_cancel = client.post(
        "/api/v1/coffee/sales-orders/dispatch",
        json={"entity_id": entity_id, "warehouse_id": wh["id"], "sales_order_ids": [cancelled_id], "confirm_full_quantities": True},
    )
    assert disp_cancel.status_code == 200
    assert disp_cancel.json()["dispatched_count"] == 0
    assert disp_cancel.json()["skipped_count"] == 1

    # Verify stock summary is -2 (10 - 12 = -2; cancelled 50 NOT deducted)
    summary = client.get(f"/api/v1/coffee/stock-summary?entity_id={entity_id}").json()
    row = next(s for s in summary if s["item_id"] == item["id"])
    assert row["on_hand_qty"] == "-2"
    assert row["is_negative"] is True

    # A historical movement without a matching document is not verified shipment.
    from sqlalchemy import select
    from app.core.errors import AppError
    from app.modules.accountant_pack.service import get_monthly_overview
    from app.modules.coffee.models import SalesDispatch, SalesOrderLedger
    from app.modules.coffee.service import dispatch_sales_orders, serialize_sales_orders
    from app.modules.coffee.schemas import SalesDispatchBatchRequest

    gen = client.app.dependency_overrides[get_db]()
    db = next(gen)
    try:
        docs = db.execute(select(SalesDispatch).where(SalesDispatch.entity_id == entity_id)
                          .order_by(SalesDispatch.id)).scalars().all()
        assert len(docs) == 2
        monthly = get_monthly_overview(db, entity_id, 2026, 2)
        assert monthly["summary"]["outbound_qty_total"] == "12.00"
        doc = docs[0]
        order = db.get(SalesOrderLedger, doc.sales_order_id)
        order.dispatch_status = "pending"
        db.delete(doc)
        db.flush()
        monthly = get_monthly_overview(db, entity_id, 2026, 2)
        assert monthly["summary"]["outbound_qty_total"] == "6.00"
        assert monthly["summary"]["warehouse_outbound_count"] == 1
        assert "OUTBOUND_DOCUMENT_MISSING" in {warning["code"] for warning in monthly["warnings"]}
        hidden = serialize_sales_orders(db, [order])[0]
        assert hidden.dispatch_status == "error"
        assert hidden.actual_outbound_qty == "0.0000"
        assert hidden.gross_profit is None
        with pytest.raises(AppError) as error:
            dispatch_sales_orders(db, SalesDispatchBatchRequest(
                entity_id=entity_id, warehouse_id=wh["id"], sales_order_ids=[order.id],
                confirm_full_quantities=True,
            ), actor=None)
        assert error.value.code == "SALES_DISPATCH_NEEDS_RECONCILIATION"
    finally:
        db.rollback()
        gen.close()

    # Trial balance strictly balanced
    tb = client.get(f"/api/v1/ledger/trial-balance?entity_id={entity_id}").json()
    assert tb["balanced"] is True
    assert tb["total_debit"] == tb["total_credit"]


def test_sales_order_auto_creates_missing_item_master(stage5_client: TestClient) -> None:
    client = stage5_client
    suffix = secrets.token_hex(3).upper()
    _login(client, "jinfenghua")
    ent = client.post(
        "/api/v1/foundation/entities",
        json={"code": f"AE{suffix}", "name": f"自动建档主体-{suffix}", "taxpayer_type": "general", "base_currency": "CNY"},
    ).json()
    entity_id = ent["id"]
    sku = f"AUTO-{suffix}"
    res = client.post(
        "/api/v1/coffee/sales-orders",
        json={
            "entity_id": entity_id,
            "order_no": f"SO-AUTO-{suffix}",
            "platform": "PDD",
            "shop_name": "自动建档测试店",
            "order_status": "已完成",
            "order_date": "2026-03-01",
            "lines": [
                {"sku_code": sku, "goods_name": "自动建档测试商品", "qty": "2", "unit_price": "9.90", "line_amount": "19.80"}
            ],
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["lines"][0]["item_id"] is not None

    items = client.get("/api/v1/coffee/items", params={"entity_id": entity_id}).json()
    hit = [i for i in items if i["sku_code"] == sku]
    assert len(hit) == 1
    assert hit[0]["item_type"] == "finished"
    assert hit[0]["name"] == "自动建档测试商品"
    assert hit[0]["note"] == "由销售出库单自动新建"
