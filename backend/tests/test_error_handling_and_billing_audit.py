from __future__ import annotations

from datetime import date
from decimal import Decimal
import time
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import (
    DataError,
    DisconnectionError,
    IntegrityError,
    InterfaceError,
    OperationalError,
    ProgrammingError,
    TimeoutError as SATimeoutError,
)

from app.core.errors import AppError, register_exception_handlers
from app.modules.coffee.billing import match_numbers
from app.modules.ledger.router import get_journal_entry
from app.modules.treasury.invoice_workbook import optional_decimal
from app.modules.treasury.router import invoice_face_preview


def _make_error_test_client() -> TestClient:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/programming")
    def raise_programming():
        raise ProgrammingError("SELECT o.raw_31_json FROM sales_order_ledger o", {}, Exception("column does not exist"))

    @app.get("/data-err")
    def raise_data_err():
        raise DataError("SELECT 1", {}, Exception("invalid input syntax"))

    @app.get("/operational")
    def raise_operational():
        raise OperationalError("SELECT 1", {}, Exception("connection timeout"))

    @app.get("/interface")
    def raise_interface():
        raise InterfaceError("SELECT 1", {}, Exception("connection already closed"))

    @app.get("/disconnect")
    def raise_disconnect():
        raise DisconnectionError("server closed the connection unexpectedly")

    @app.get("/pool-timeout")
    def raise_pool_timeout():
        raise SATimeoutError("QueuePool limit overflow")

    @app.get("/integrity")
    def raise_integrity():
        raise IntegrityError("INSERT INTO t VALUES (1)", {}, Exception("duplicate key"))

    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("path", ["/programming", "/data-err"])
def test_sql_bugs_return_500_not_503_and_never_leak_sql(path: str):
    client = _make_error_test_client()
    res = client.get(path)
    assert res.status_code == 500
    body = res.json()
    assert body["code"] == "INTERNAL_ERROR"
    assert "SELECT" not in body["message"]
    assert "raw_31_json" not in body["message"]


@pytest.mark.parametrize("path", ["/operational", "/interface", "/disconnect", "/pool-timeout"])
def test_transient_db_errors_return_503_database_unavailable(path: str):
    client = _make_error_test_client()
    res = client.get(path)
    assert res.status_code == 503
    body = res.json()
    assert body["code"] == "DATABASE_UNAVAILABLE"
    assert "SELECT" not in body["message"]


def test_integrity_error_returns_409_data_conflict():
    client = _make_error_test_client()
    res = client.get("/integrity")
    assert res.status_code == 409
    assert res.json()["code"] == "DATA_CONFLICT"


def test_journal_and_invoice_404_use_structured_app_error():
    db = Mock()
    db.get.return_value = None
    actor = SimpleNamespace(id=1, username="tester", roles={"owner"})

    with pytest.raises(AppError) as je_exc:
        get_journal_entry(entry_id=999999, entity_id=1, _=actor, db=db)
    assert je_exc.value.status_code == 404
    assert je_exc.value.code == "JOURNAL_NOT_FOUND"

    with pytest.raises(AppError) as inv_exc:
        invoice_face_preview(invoice_id=999999, db=db, storage=Mock(), actor=actor)
    assert inv_exc.value.status_code == 404
    assert inv_exc.value.code == "INVOICE_NOT_FOUND"


def _make_billing_row(i: int, order_no: str | None = None, web: str | None = None):
    return SimpleNamespace(
        id=i,
        order_no=order_no or f"ERP-{i}",
        raw_31_json={"网店订单号": web if web is not None else f"{i:019d}", "销售渠道": "得物-店一"},
        platform="",
        shop_name="得物-店一",
        total_sales_amount=Decimal("10.00"),
        currency_code="CNY",
        dispatch_status="dispatched",
        order_status="已完成",
        order_date=date(2026, 6, 1),
    )


class _FakeBillingDb:
    def __init__(self, rows, notes, logs=()):
        self._rows = rows
        self._notes = notes
        self._logs = logs
        self._scalar_calls = 0

    def scalars(self, stmt):
        self._scalar_calls += 1
        return iter(self._rows if self._scalar_calls == 1 else self._logs)

    def execute(self, stmt):
        return iter(self._notes)


def test_match_numbers_remark_token_boundaries_tie_break_and_special_chars():
    rows = [
        _make_billing_row(1, order_no="ERP-10", web="WEB-10"),
        _make_billing_row(2, order_no="ERP-20", web="WEB-20"),
        _make_billing_row(3, order_no="SO 30/99", web="SO 30/99"),
    ]
    notes = [
        ("INV-SUBSTRING", "得物：ERP-100,WEB-100"),
        ("INV-FIRST", "得物：WEB-20"),
        ("INV-SECOND", "得物：ERP-20"),
        ("INV-SPECIAL", "备注：SO 30/99，已开"),
    ]
    res = match_numbers(_FakeBillingDb(rows, notes), 1, ["ERP-10", "ERP-20", "SO 30/99"])

    # ERP-10 must NOT falsely match ERP-100.
    assert [m["erp_no"] for m in res["matched"]] == ["ERP-10"]
    skipped = {s["input_no"]: s for s in res["skipped"]}
    # Earliest invoice in notes (INV-FIRST) must win over INV-SECOND.
    assert skipped["ERP-20"]["code"] == "remark_exists"
    assert "INV-FIRST" in skipped["ERP-20"]["reason"]
    assert "WEB-20" in skipped["ERP-20"]["reason"]
    # Non-token ref with space/slash still falls back cleanly to contains_order_reference.
    assert skipped["SO 30/99"]["code"] == "remark_exists"
    assert "INV-SPECIAL" in skipped["SO 30/99"]["reason"]


def test_match_numbers_large_scale_is_linear():
    rows = [_make_billing_row(i) for i in range(1, 1001)]
    notes = [(f"INV-{i}", f"得物：{i + 10000:019d},ERP-{i + 10000}") for i in range(5000)]
    notes.append(("INV-HIT", "得物：0000000000000000500"))
    inputs = [f"ERP-{i}" for i in range(1, 1001)]

    started = time.perf_counter()
    res = match_numbers(_FakeBillingDb(rows, notes), 1, inputs)
    elapsed = time.perf_counter() - started

    assert res["matched_count"] == 999
    assert len(res["skipped"]) == 1
    assert res["skipped"][0]["code"] == "remark_exists"
    assert res["skipped"][0]["erp_no"] == "ERP-500"
    assert elapsed < 1.0, f"Expected linear-time match_numbers (<1s), took {elapsed:.3f}s"


def test_optional_decimal_handles_invalid_and_valid_values():
    assert optional_decimal("12.345") == Decimal("12.345000")
    assert optional_decimal("1,234.50") == Decimal("1234.500000")
    assert optional_decimal("--") is None
    assert optional_decimal("not-a-number") is None


# ---------------------------------------------------------------------------
# Round-2 Business Logic Audit Regression Tests
# ---------------------------------------------------------------------------

def test_stocktake_inactive_warehouse_as_of_summary_and_post_draft_stale_guard():
    from datetime import datetime, timedelta, timezone
    from app.modules.coffee.models import InventoryMovement, Item, StocktakeLine, Warehouse
    from app.modules.coffee.schemas import StocktakeCreateRequest, StocktakeLineIn
    from app.modules.coffee.service import confirm_stocktake, create_stocktake, get_stock_summary
    from app.modules.ledger.models import Account
    from test_coffee_logic_fixes import _make_db

    db, actor = _make_db()
    StocktakeLine.__table__.create(db.get_bind(), checkfirst=True)
    db.add(Account(id=13, code="5602", name="管理费用", category="expense", normal_side="debit", is_active=True))
    db.add(
        Warehouse(
            id=99,
            entity_id=1,
            code="WH-OFF",
            name="停用仓",
            warehouse_type="b2c",
            is_sellable=False,
            is_active=False,
            created_by=1,
        )
    )
    db.add(
        Item(
            id=210,
            entity_id=1,
            sku_code="FG-ST",
            name="冷萃液",
            item_type="finished",
            uom_code="PCS",
            logical_warehouse_id=1,
            latest_purchase_unit_cost=Decimal("8.000000"),
            is_active=True,
        )
    )
    t0 = datetime(2026, 8, 20, 10, 0, 0, tzinfo=timezone.utc)
    db.add_all(
        [
            InventoryMovement(
                movement_no="MV-AUG01",
                entity_id=1,
                warehouse_id=1,
                item_id=210,
                inventory_type="finished",
                movement_date=date(2026, 8, 1),
                movement_type="purchase_in",
                qty_delta=Decimal("100"),
                unit_cost=Decimal("8"),
                total_cost=Decimal("800"),
                created_by=1,
                created_at=t0,
            ),
            InventoryMovement(
                movement_no="MV-AUG15",
                entity_id=1,
                warehouse_id=1,
                item_id=210,
                inventory_type="finished",
                movement_date=date(2026, 8, 15),
                movement_type="outbound",
                qty_delta=Decimal("-30"),
                unit_cost=Decimal("8"),
                total_cost=Decimal("240"),
                created_by=1,
                created_at=t0,
            ),
        ]
    )
    db.commit()

    # Inactive warehouse rejected on create
    with pytest.raises(AppError) as wh_exc:
        create_stocktake(
            db,
            StocktakeCreateRequest(
                entity_id=1,
                warehouse_id=99,
                stocktake_date=date(2026, 8, 10),
                lines=[StocktakeLineIn(item_id=210, actual_qty=Decimal("10"))],
            ),
            actor,
        )
    assert wh_exc.value.code == "WAREHOUSE_NOT_FOUND"

    # Date-aware stock summary returns historical 100 as of Aug 10 vs live 70
    as_of_rows = get_stock_summary(db, entity_id=1, as_of_date=date(2026, 8, 10))
    live_rows = get_stock_summary(db, entity_id=1)
    assert Decimal(next(r.on_hand_qty for r in as_of_rows if r.item_id == 210)) == Decimal("100")
    assert Decimal(next(r.on_hand_qty for r in live_rows if r.item_id == 210)) == Decimal("70")

    # Post-draft movement on a LATER movement_date (> stocktake_date) triggers STALE_STOCKTAKE
    st = create_stocktake(
        db,
        StocktakeCreateRequest(
            entity_id=1,
            warehouse_id=1,
            stocktake_date=date(2026, 8, 10),
            lines=[StocktakeLineIn(item_id=210, actual_qty=Decimal("105"))],
        ),
        actor,
    )
    st.created_at = t0 + timedelta(seconds=10)
    db.add(
        InventoryMovement(
            movement_no="MV-AUG18-LATER",
            entity_id=1,
            warehouse_id=1,
            item_id=210,
            inventory_type="finished",
            movement_date=date(2026, 8, 18),
            movement_type="outbound",
            qty_delta=Decimal("-5"),
            unit_cost=Decimal("8"),
            total_cost=Decimal("40"),
            created_by=1,
            created_at=t0 + timedelta(seconds=20),
        )
    )
    db.commit()

    with pytest.raises(AppError) as stale_exc:
        confirm_stocktake(db, st.id, actor)
    assert stale_exc.value.code == "STALE_STOCKTAKE"


def test_sales_dispatch_inactive_item_precheck_and_auto_dispatch_label():
    from app.modules.coffee.schemas import SalesDispatchBatchRequest
    from app.modules.coffee.service import dispatch_sales_orders
    from test_coffee_auto_dispatch import _add_item, _add_lot, _add_order, _make_db

    db, actor = _make_db()
    _add_item(db, 100, "SKU-ACTIVE", "正常咖啡")
    inactive = _add_item(db, 101, "SKU-STOP", "停用礼盒")
    inactive.is_active = False
    _add_lot(db, 1, 100, date(2026, 8, 1), 10)
    _add_lot(db, 2, 101, date(2026, 8, 1), 10)
    _add_order(db, 1, order_no="SO-OK", order_date=date(2026, 8, 5), ship_date=date(2026, 8, 5), lines=[(100, "SKU-ACTIVE", 2)])
    _add_order(db, 2, order_no="SO-INACTIVE", order_date=date(2026, 8, 6), ship_date=date(2026, 8, 6), lines=[(101, "SKU-STOP", 1)])
    db.commit()

    # Standard batch fails fast in precheck without mutating SO-OK
    with pytest.raises(AppError) as exc:
        dispatch_sales_orders(
            db,
            SalesDispatchBatchRequest(entity_id=1, warehouse_id=1, sales_order_ids=[1, 2], use_order_quantity=True),
            actor,
        )
    assert exc.value.code == "INACTIVE_SALES_ITEM"

    # Auto-dispatch dispatches SO-OK and skips SO-INACTIVE with explicit inactive label
    res = dispatch_sales_orders(
        db,
        SalesDispatchBatchRequest(entity_id=1, warehouse_id=1, dispatch_mode="ship_time", use_order_quantity=True),
        actor,
    )
    assert res.dispatched_count == 1
    assert res.skipped_insufficient_count == 1
    assert len(res.shortage_summary) == 1
    assert "货品已停用" in res.shortage_summary[0].item_name


def test_b2b_convert_requires_single_sellable_warehouse_capacity():
    from app.modules.coffee.b2b import convert_quote
    from app.modules.coffee.models import B2BQuotation, Warehouse
    from test_coffee_auto_dispatch import _add_item, _add_lot, _make_db

    db, actor = _make_db()
    B2BQuotation.__table__.create(db.get_bind(), checkfirst=True)
    _add_item(db, 100, "SKU-B2B", "B2B精品豆")
    db.add(
        Warehouse(
            id=2,
            entity_id=1,
            code="WH-SELL-2",
            name="分仓二",
            warehouse_type="b2c",
            is_sellable=True,
            is_active=True,
        )
    )
    # 20 in WH 1 + 20 in WH 2 = 40 total across warehouses, but neither single warehouse has 30!
    _add_lot(db, 1, 100, date(2026, 8, 1), 20)
    lot2 = _add_lot(db, 2, 100, date(2026, 8, 1), 20)
    lot2.warehouse_id = 2
    q = B2BQuotation(
        id=1,
        entity_id=1,
        customer_id=1,
        quote_no="B2B-TEST-001",
        quote_date=date(2026, 8, 10),
        valid_days=5,
        status="draft",
        created_by=1,
        snapshot={
            "seller_name": "咖啡主体",
            "customer_name": "大客户",
            "lines": [
                {
                    "item_id": 100,
                    "sku_code": "SKU-B2B",
                    "name": "B2B精品豆",
                    "uom_code": "PCS",
                    "boxes": 3,
                    "units_per_box": 10,
                    "unit_price": "20.00",
                    "amount": "600.00",
                    "remark": "",
                }
            ],
            "total": "600.00",
        },
    )
    db.add(q)
    db.commit()

    with pytest.raises(AppError) as exc:
        convert_quote(1, db=db, actor=actor)
    assert exc.value.code == "INSUFFICIENT_STOCK"
    assert "单仓可售库存不足" in exc.value.message

    # Top up WH 2 to 35 -> single sellable warehouse can now fulfill 30
    lot3 = _add_lot(db, 3, 100, date(2026, 8, 2), 15)
    lot3.warehouse_id = 2
    db.commit()
    converted = convert_quote(1, db=db, actor=actor)
    assert converted["status"] == "converted"
    assert converted["sales_order_id"] is not None


def test_cloud_invoice_backfill_dedups_repeated_snapshots_and_preserves_double_lines(tmp_path):
    import json
    from app.modules.tax_integration.cloud_invoice_line_backfill import (
        canonical_from_acc_row,
        load_source_snapshot_file,
        plan_invoice_backfill,
    )

    entry = {
        "发票号码": "INV-DUP-1",
        "开票日期": "2026-12-29",
        "ename": "*软饮料*挂耳咖啡",
        "taxRateText": "13%",
        "金额": "100.00",
        "税额": "13.00",
        "unit": "盒",
        "quality": 10,
        "price": 10.0,
    }
    snap_path = tmp_path / "source_snap.json"
    snap_path.write_text(
        json.dumps(
            {
                "directions": {
                    "input": {
                        "headers": [{"发票号码": "INV-DUP-1", "合计金额": "100.00", "合计税额": "13.00"}],
                        "entries": [entry, dict(entry)],
                    }
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    loaded, stats = load_source_snapshot_file(snap_path)
    assert len(loaded[("input", "INV-DUP-1")]) == 1
    assert stats["entries"] == 1
    assert loaded[("input", "INV-DUP-1")][0]["issue_date"] == "2026-12-29"

    # Even without headers, plan_invoice_backfill collapses exact k-fold repeated dumps for a 1-line invoice
    local_single = [
        SimpleNamespace(
            line_no=1,
            item_name="*软饮料*挂耳咖啡",
            spec=None,
            unit=None,
            quantity=None,
            unit_price=None,
            amount_excl_tax=Decimal("100.00"),
            tax_amount=Decimal("13.00"),
        )
    ]
    c_line = canonical_from_acc_row(entry)
    plan_single = plan_invoice_backfill(local_single, [c_line, dict(c_line)])
    assert plan_single["status"] == "planned"
    assert len(plan_single["plans"]) == 1

    # Genuine 2-identical-line invoice (2 local lines, 2 cloud lines) is preserved 1:1
    local_double = [
        SimpleNamespace(
            line_no=1,
            item_name="*软饮料*挂耳咖啡",
            spec=None,
            unit=None,
            quantity=None,
            unit_price=None,
            amount_excl_tax=Decimal("100.00"),
            tax_amount=Decimal("13.00"),
        ),
        SimpleNamespace(
            line_no=2,
            item_name="*软饮料*挂耳咖啡",
            spec=None,
            unit=None,
            quantity=None,
            unit_price=None,
            amount_excl_tax=Decimal("100.00"),
            tax_amount=Decimal("13.00"),
        ),
    ]
    plan_double = plan_invoice_backfill(local_double, [c_line, dict(c_line)])
    assert plan_double["status"] == "planned"
    assert len(plan_double["plans"]) == 2


def test_scoped_invoice_read_authorizes_ops_clerk_with_scope_and_blocks_without_scope():
    from sqlalchemy import create_engine, insert
    from sqlalchemy.orm import sessionmaker
    from app.modules.business_bridge.models import alloc, classify, scope
    from app.modules.foundation.deps import CurrentUser
    from app.modules.projects.models import ExhibitionCostTarget
    from app.modules.treasury.models import Invoice
    from app.modules.treasury.router import _authorize_scoped_invoice_read, _business_line_invoice_match

    engine = create_engine("sqlite:///:memory:")
    for tbl in [Invoice.__table__, alloc, classify, scope, ExhibitionCostTarget.__table__]:
        tbl.create(engine, checkfirst=True)
    db = sessionmaker(bind=engine)()

    ops_user = CurrentUser(
        id=7,
        username="ops_exh",
        display_name="会务运营",
        email="ops@example.com",
        roles={"ops_clerk"},
        ip_address="127.0.0.1",
    )
    # Without DataScope -> 403 FORBIDDEN
    with pytest.raises(AppError) as denied:
        _authorize_scoped_invoice_read(db, ops_user, business_line_id=2)
    assert denied.value.status_code == 403

    # Grant DataScope on (entity=1, business_line=2) -> allowed with scoped filters
    db.execute(insert(scope).values(user_id=7, entity_id=1, business_line_id=2, can_classify=True))
    db.commit()
    is_fin, conds = _authorize_scoped_invoice_read(db, ops_user, business_line_id=2)
    assert is_fin is False
    assert len(conds) == 2

    # Verify _business_line_invoice_match matches direct alloc, red-inherited blue alloc, and legacy business_line_id
    from datetime import date as _date
    from sqlalchemy import select as _select

    def _inv(iid: int, no: str, *, is_red: bool = False, orig_id: int | None = None, legacy_bl: int | None = None):
        return Invoice(
            id=iid,
            entity_id=1,
            invoice_no=no,
            invoice_type="electronic_normal",
            direction="input",
            issue_date=_date(2026, 9, 1),
            period_ym="2026-09",
            counterparty_name="会务供应商",
            currency_code="CNY",
            amount_excl_tax=Decimal("-100.00") if is_red else Decimal("100.00"),
            tax_amount=Decimal("-6.00") if is_red else Decimal("6.00"),
            total_amount=Decimal("-106.00") if is_red else Decimal("106.00"),
            base_amount_excl_tax=Decimal("-100.00") if is_red else Decimal("100.00"),
            base_tax_amount=Decimal("-6.00") if is_red else Decimal("6.00"),
            base_total_amount=Decimal("-106.00") if is_red else Decimal("106.00"),
            tax_status="pending",
            is_red=is_red,
            original_invoice_id=orig_id,
            business_line_id=legacy_bl,
            source_key=f"s:{iid}",
            created_by=1,
        )

    db.add_all(
        [
            _inv(1, "BLUE-EXH"),
            _inv(2, "RED-INHERIT", is_red=True, orig_id=1),
            _inv(3, "LEGACY-EXH", legacy_bl=2),
            _inv(4, "UNASSIGNED"),
        ]
    )
    db.execute(insert(alloc).values(id=1, invoice_id=1, business_line_id=2, net=Decimal("100"), tax=Decimal("6"), reason="test", active=True, created_by=1))
    db.commit()

    matched_ids = set(db.scalars(_select(Invoice.id).where(_business_line_invoice_match(alloc, 2))).all())
    assert matched_ids == {1, 2, 3}
