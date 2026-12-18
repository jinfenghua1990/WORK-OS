from __future__ import annotations

import secrets
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.database import build_engine, build_session_factory, get_db
from app.core.storage import LocalStorageBackend
from app.main import create_app
from app.modules.evidence.router import get_storage


@pytest.fixture()
def stage4_client(tmp_path: Path):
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


def test_stage4_l4_coffee_po_cost_fifo_negative_outbound_and_stocktake(stage4_client: TestClient) -> None:
    client = stage4_client
    suffix = secrets.token_hex(3).upper()

    _login(client, "jinfenghua")
    ent = client.post(
        "/api/v1/foundation/entities",
        json={"code": f"L4E{suffix}", "name": f"L4咖啡主体-{suffix}", "taxpayer_type": "general", "base_currency": "CNY"},
    ).json()
    entity_id = ent["id"]

    supp = client.post(
        "/api/v1/foundation/parties",
        json={"entity_id": entity_id, "code": f"SP{suffix}", "name": f"咖啡烘焙厂-{suffix}", "party_roles": ["supplier"]},
    ).json()

    for ym in ("2026-01",):
        assert client.post("/api/v1/ledger/periods", json={"entity_id": entity_id, "period_ym": ym, "is_opening": False}).status_code == 201

    # 1. Create Warehouse, Finished Coffee (BOM & mode=none), Consumable, and Packaging BOM
    wh = client.post(
        "/api/v1/coffee/warehouses",
        json={"entity_id": entity_id, "code": f"WH-{suffix}", "name": f"杭州主仓-{suffix}", "warehouse_type": "owned", "is_sellable": True},
    )
    assert wh.status_code == 200, wh.text
    wh_id = wh.json()["id"]
    factory = client.post("/api/v1/coffee/warehouses", json={
        "entity_id": entity_id, "code": f"PK-{suffix}", "name": "工厂耗材仓",
        "warehouse_type": "factory", "is_sellable": False,
    })
    assert factory.status_code == 200, factory.text
    factory_id = factory.json()["id"]
    packaging_source = {"packaging_warehouse_id": factory_id}

    bean = client.post(
        "/api/v1/coffee/items",
        json={
            "entity_id": entity_id,
            "logical_warehouse_id": wh_id,
            "sku_code": f"CB-{suffix}",
            "name": "拼配咖啡豆250g",
            "item_type": "finished",
            "uom_code": "pcs",
            "packaging_mode": "bom",
            "latest_purchase_unit_cost": "0",
            "safety_stock_qty": "20",
        },
    ).json()

    bean_nopkg = client.post(
        "/api/v1/coffee/items",
        json={
            "entity_id": entity_id,
            "logical_warehouse_id": wh_id,
            "sku_code": f"CB-NP-{suffix}",
            "name": "礼盒装咖啡(mode=none)",
            "item_type": "finished",
            "uom_code": "pcs",
            "packaging_mode": "none",
            "latest_purchase_unit_cost": "0",
            "safety_stock_qty": "5",
        },
    ).json()

    bag = client.post(
        "/api/v1/coffee/items",
        json={
            "entity_id": entity_id,
            "logical_warehouse_id": factory_id,
            "sku_code": f"PKG-{suffix}",
            "name": "牛皮纸包装袋",
            "item_type": "consumable",
            "uom_code": "pcs",
            "packaging_mode": "none",
            "latest_purchase_unit_cost": "0",
            "safety_stock_qty": "50",
        },
    ).json()

    bom = client.post(
        "/api/v1/coffee/packaging-boms",
        json={"entity_id": entity_id, "finished_item_id": bean["id"], "consumable_item_id": bag["id"], "qty_per_unit": "1"},
    )
    assert bom.status_code == 200, bom.text

    # 2. Purchase Order for Consumable & Finished Coffee + Cost Allocation
    po_pkg = client.post(
        "/api/v1/coffee/purchase-orders",
        json={
            "entity_id": entity_id,
            "supplier_party_id": supp["id"],
            "order_date": "2026-01-05",
            "currency_code": "CNY",
            "lines": [{"item_id": bag["id"], "qty_ordered": "100", "unit_price_excl_tax": "1.500000", "tax_rate": "0.130000"}],
        },
    ).json()
    assert po_pkg["total_goods_amount"] == "150.00"

    gr_pkg = client.post(
        "/api/v1/coffee/goods-receipts",
        json={
            "entity_id": entity_id,
            "po_id": po_pkg["id"],
            "warehouse_id": factory_id,
            "receipt_date": "2026-01-06",
            "lines": [{"po_line_id": po_pkg["lines"][0]["id"], "qty_received": "100"}],
        },
    )
    assert gr_pkg.status_code == 200, gr_pkg.text
    assert gr_pkg.json()["status"] == "draft"
    pkg_id = gr_pkg.json()["id"]
    direct = f"/api/v1/coffee/direct-goods-receipts/{pkg_id}"
    assert client.patch(direct, json={"note": "错用直接入库"}).status_code == 409
    assert client.post(direct + "/confirm").status_code == 409
    assert client.post(direct + "/reverse", json={"reason": "错用直接入库"}).status_code == 409
    gr_pkg = client.post(f"/api/v1/coffee/goods-receipts/{pkg_id}/confirm")
    assert gr_pkg.status_code == 200, gr_pkg.text
    assert gr_pkg.json()["status"] == "posted"


    po_bean = client.post(
        "/api/v1/coffee/purchase-orders",
        json={
            "entity_id": entity_id,
            "supplier_party_id": supp["id"],
            "order_date": "2026-01-04",
            "currency_code": "CNY",
            "lines": [
                {"item_id": bean["id"], "qty_ordered": "50", "unit_price_excl_tax": "20.000000", "tax_rate": "0.130000"},
                {"item_id": bean_nopkg["id"], "qty_ordered": "10", "unit_price_excl_tax": "50.000000", "tax_rate": "0.130000"},
            ],
        },
    ).json()
    # Allocate 150.00 freight by_amount (1000:500 -> 100.00 to bean, 50.00 to bean_nopkg)
    po_alloc = client.post(
        f"/api/v1/coffee/purchase-orders/{po_bean['id']}/allocate-cost",
        json={"cost_type": "freight", "amount": "150.00", "allocation_method": "by_amount"},
    )
    assert po_alloc.status_code == 200, po_alloc.text
    assert po_alloc.json()["lines"][0]["effective_unit_cost"] == "22.000000"
    assert po_alloc.json()["lines"][1]["effective_unit_cost"] == "55.000000"

    def stock(item_id: int) -> int:
        rows = client.get(f"/api/v1/coffee/stock-summary?entity_id={entity_id}").json()
        return next((int(row["on_hand_qty"]) for row in rows if row["item_id"] == item_id), 0)

    def register(quantities: list[tuple[int, str]], key: str | None = None):
        return client.post("/api/v1/coffee/goods-receipts", json={
            "entity_id": entity_id,
            "po_id": po_bean["id"],
            "warehouse_id": wh_id,
            "receipt_date": "2026-01-10",
            "request_id": key or str(uuid4()),
            "lines": [{"po_line_id": line, "qty_received": qty} for line, qty in quantities],
        })

    line = po_bean["lines"][0]["id"]
    other_line = po_bean["lines"][1]["id"]
    request_id = str(uuid4())
    first = register([(line, "4")], request_id)
    assert first.status_code == 200, first.text
    receipt_id = first.json()["id"]
    assert first.json()["status"] == "draft"
    assert first.json()["journal_entry_id"] is None
    assert first.json()["subledger_item_id"] is None
    assert stock(bean["id"]) == 0 and stock(bag["id"]) == 100
    assert register([(line, "4")], request_id).json()["id"] == receipt_id
    assert register([(line, "5")], request_id).status_code == 409
    assert register([(line, "1"), (line, "1")]).status_code == 400

    wrong_warehouse = client.post(f"/api/v1/coffee/goods-receipts/{receipt_id}/confirm",
                                  json={"packaging_warehouse_id": wh_id})
    assert wrong_warehouse.status_code == 409, wrong_warehouse.text
    assert stock(bean["id"]) == 0 and stock(bag["id"]) == 100

    with ThreadPoolExecutor(max_workers=2) as executor:
        replies = list(executor.map(
            lambda _: client.post(f"/api/v1/coffee/goods-receipts/{receipt_id}/confirm", json=packaging_source), range(2)
        ))
    for confirmed in replies:
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["id"] == receipt_id
        assert confirmed.json()["status"] == "posted"
        assert confirmed.json()["warehouse_id"] == wh_id
        assert confirmed.json()["packaging_warehouse_id"] == factory_id
        assert confirmed.json()["packaging_warehouse_name"] == "工厂耗材仓"
        assert stock(bean["id"]) == 4 and stock(bag["id"]) == 96
    assert client.post(f"/api/v1/coffee/goods-receipts/{receipt_id}/confirm",
                       json={"packaging_warehouse_id": wh_id}).status_code == 409
    movements = client.get(f"/api/v1/coffee/movements?entity_id={entity_id}").json()
    related = {(m["movement_type"], m["warehouse_id"], m["qty_delta"])
               for m in movements if m["source_type"] == "goods_receipt" and m["source_id"] == str(receipt_id)}
    assert related == {("purchase_in", wh_id, "4"), ("packaging_use", factory_id, "-4")}

    # The only packaging lot arrived Jan 6; a Jan 5 receipt must not consume it.
    too_early = client.post("/api/v1/coffee/goods-receipts", json={
        "entity_id": entity_id,
        "po_id": po_bean["id"],
        "warehouse_id": wh_id,
        "receipt_date": "2026-01-05",
        "request_id": str(uuid4()),
        "lines": [{"po_line_id": line, "qty_received": "1"}],
    })
    assert too_early.status_code == 200, too_early.text
    bad_id = too_early.json()["id"]
    failed = client.post(f"/api/v1/coffee/goods-receipts/{bad_id}/confirm", json=packaging_source)
    assert failed.status_code == 409, failed.text
    assert stock(bean["id"]) == 4 and stock(bag["id"]) == 96
    receipts = client.get(f"/api/v1/coffee/goods-receipts?entity_id={entity_id}").json()
    blocked = next(row for row in receipts if row["id"] == bad_id)
    assert blocked["status"] == "draft" and blocked["journal_entry_id"] is None

    second = register([(line, "3")])
    assert second.status_code == 200, second.text
    second = client.post(f"/api/v1/coffee/goods-receipts/{second.json()['id']}/confirm", json=packaging_source)
    assert second.status_code == 200, second.text
    assert stock(bean["id"]) == 7 and stock(bag["id"]) == 93
    orders = client.get(f"/api/v1/coffee/purchase-orders?entity_id={entity_id}").json()
    partial = next(order for order in orders if order["id"] == po_bean["id"])
    assert partial["status"] == "partial_received"
    assert partial["lines"][0]["qty_received"] == "7"

    gr_bean = register([(line, "43"), (other_line, "10")])
    assert gr_bean.status_code == 200, gr_bean.text
    gr_bean = client.post(f"/api/v1/coffee/goods-receipts/{gr_bean.json()['id']}/confirm", json=packaging_source)
    assert gr_bean.status_code == 200, gr_bean.text
    assert gr_bean.json()["packaging_journal_entry_id"] is not None

    # 3. Negative Stock Outbound (-库存出库): bean has 50, outbound 70 -> shortage 20!
    out_res = client.post(
        "/api/v1/coffee/outbound",
        json={
            "entity_id": entity_id,
            "warehouse_id": wh_id,
            "item_id": bean["id"],
            "movement_date": "2026-01-15",
            "qty": "70",
            "allow_negative": True,
            "post_gl_cogs": True,
            "note": "允许负库存出库测试",
        },
    )
    assert out_res.status_code == 200, out_res.text
    out_data = out_res.json()
    assert out_data["is_negative_stock"] is True
    assert out_data["shortage_qty"] == "20"
    assert out_data["total_cost"] == "1540.00"  # 70 * 22.000000

    # Verify Stock Summary shows -20 on hand for bean, 50 for bag
    summary = client.get(f"/api/v1/coffee/stock-summary?entity_id={entity_id}").json()
    bean_sum = next(s for s in summary if s["item_id"] == bean["id"])
    bag_sum = next(s for s in summary if s["item_id"] == bag["id"])
    assert bean_sum["on_hand_qty"] == "-20"
    assert bean_sum["is_negative"] is True
    assert bag_sum["on_hand_qty"] == "50"

    # 4. Stocktake (bag book=50, actual=48 -> diff=-2) -> Confirm & post L2 JE
    st = client.post(
        "/api/v1/coffee/stocktakes",
        json={
            "entity_id": entity_id,
            "warehouse_id": factory_id,
            "stocktake_date": "2026-01-20",
            "lines": [{"item_id": bag["id"], "actual_qty": "48", "reason": "包材破损"}],
        },
    )
    assert st.status_code == 200, st.text
    assert st.json()["lines"][0]["diff_qty"] == "-2"
    st_ok = client.post(f"/api/v1/coffee/stocktakes/{st.json()['id']}/confirm")
    assert st_ok.status_code == 200, st_ok.text
    assert st_ok.json()["status"] == "confirmed"
    assert st_ok.json()["journal_entry_id"] is not None

    # Trial balance strictly balanced
    tb = client.get(f"/api/v1/ledger/trial-balance?entity_id={entity_id}").json()
    assert tb["balanced"] is True
    assert tb["total_debit"] == tb["total_credit"]
