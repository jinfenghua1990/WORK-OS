"""Unit tests for dual-strategy coffee sales auto-dispatch (ship_time & random) and backwards compatibility."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.core.errors import AppError
from app.modules.coffee.models import (
    FifoConsumption,
    GoodsReceipt,
    InventoryLot,
    InventoryMovement,
    Item,
    SalesDispatch,
    SalesOrderLedger,
    SalesOrderLedgerLine,
    Warehouse,
)
from app.modules.coffee.schemas import SalesDispatchBatchRequest
from app.modules.coffee.service import dispatch_sales_orders
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import AuditLog, Currency, Entity, Party, Uom, User
from app.modules.ledger.models import Account, AccountingPeriod, JournalEntry, JournalLine


def _make_db():
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _register_pg_compat(dbapi_conn, _conn_record):
        dbapi_conn.create_function("hashtextextended", 2, lambda s, seed: hash((s, seed)) & 0x7FFFFFFF)
        dbapi_conn.create_function("pg_advisory_xact_lock", 1, lambda _k: None)

    @event.listens_for(engine, "before_cursor_execute", retval=True)
    def _sqlite_identity(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().startswith("CREATE TABLE"):
            statement = statement.replace("\tid BIGINT NOT NULL", "\tid INTEGER NOT NULL")
        return statement, parameters

    tables = [
        Currency.__table__,
        Uom.__table__,
        Entity.__table__,
        User.__table__,
        Party.__table__,
        AuditLog.__table__,
        Account.__table__,
        AccountingPeriod.__table__,
        JournalEntry.__table__,
        JournalLine.__table__,
        Warehouse.__table__,
        Item.__table__,
        GoodsReceipt.__table__,
        InventoryLot.__table__,
        InventoryMovement.__table__,
        FifoConsumption.__table__,
        SalesOrderLedger.__table__,
        SalesOrderLedgerLine.__table__,
        SalesDispatch.__table__,
    ]
    for tbl in tables:
        tbl.create(engine, checkfirst=True)
    db = sessionmaker(bind=engine)()

    db.add(Currency(code="CNY", name="人民币", symbol="¥", minor_unit=2))
    db.add(Uom(code="PCS", name="个", decimal_places=0))
    db.add(Entity(id=1, code="E1", name="咖啡主体", base_currency="CNY"))
    db.add(User(id=1, username="owner", password_hash="x", display_name="Owner"))
    db.add_all(
        [
            Account(id=10, code="5401", name="主营业务成本", category="expense", normal_side="debit", is_active=True),
            Account(id=11, code="1405", name="库存商品", category="asset", normal_side="debit", is_active=True),
            Account(id=12, code="1403", name="原材料", category="asset", normal_side="debit", is_active=True),
        ]
    )
    db.add(AccountingPeriod(entity_id=1, period_ym="2026-07", status="closed"))
    db.add(AccountingPeriod(entity_id=1, period_ym="2026-08", status="open"))
    db.add(
        Warehouse(
            id=1,
            entity_id=1,
            code="WH-SELL",
            name="常州发货仓",
            warehouse_type="b2c",
            is_sellable=True,
            is_active=True,
        )
    )
    db.commit()
    actor = CurrentUser(
        id=1,
        username="owner",
        display_name="Owner",
        email="owner@example.com",
        roles={"owner", "finance_approver"},
        ip_address="127.0.0.1",
    )
    return db, actor


def _add_item(db, item_id: int, sku: str, name: str = "咖啡商品") -> Item:
    it = Item(
        id=item_id,
        entity_id=1,
        sku_code=sku,
        name=name,
        item_type="finished",
        uom_code="PCS",
        logical_warehouse_id=1,
        latest_purchase_unit_cost=Decimal("10.000000"),
        is_active=True,
    )
    db.add(it)
    return it


def _add_lot(db, lot_id: int, item_id: int, receipt_date: date, qty: int, unit_cost: str = "10.000000") -> InventoryLot:
    lot = InventoryLot(
        id=lot_id,
        entity_id=1,
        warehouse_id=1,
        item_id=item_id,
        lot_no=f"LOT-{lot_id}",
        receipt_date=receipt_date,
        original_qty=Decimal(qty),
        remaining_qty=Decimal(qty),
        unit_cost=Decimal(unit_cost),
        source_type="manual",
        source_id="seed",
        created_by=1,
    )
    db.add(lot)
    return lot


def _add_order(
    db,
    order_id: int,
    *,
    order_no: str,
    order_date: date,
    ship_date: date | None,
    lines: list[tuple[int, str, int]],
    raw_31_json: dict | None = None,
    order_status: str = "已发货",
    dispatch_status: str = "pending",
) -> SalesOrderLedger:
    so = SalesOrderLedger(
        id=order_id,
        entity_id=1,
        order_no=order_no,
        order_date=order_date,
        ship_date=ship_date,
        order_status=order_status,
        dispatch_status=dispatch_status,
        total_sales_amount=Decimal("100.0000"),
        source_system="sales_ledger_31",
        source_key=f"k:{order_no}",
        raw_31_json=raw_31_json or {},
        created_by=1,
    )
    db.add(so)
    for line_no, (item_id, sku, qty) in enumerate(lines, start=1):
        db.add(
            SalesOrderLedgerLine(
                sales_order_id=order_id,
                line_no=line_no,
                sku_code=sku,
                goods_name=sku,
                item_id=item_id,
                qty=Decimal(qty),
                actual_outbound_qty=Decimal("0"),
                unit_price=Decimal("50.00"),
                line_amount=Decimal(qty) * Decimal("50.00"),
            )
        )
    return so


def test_ship_time_sort_precision_fallback_and_date_aware_fifo():
    db, actor = _make_db()
    _add_item(db, 100, "SKU-A")
    # Two lots at different costs & receipt dates so dispatch sequence directly determines FIFO unit cost!
    # Lot 1 (Aug 1, qty 3, cost 10), Lot 2 (Aug 6, qty 5, cost 20).
    _add_lot(db, 1, 100, date(2026, 8, 1), 3, "10.000000")
    _add_lot(db, 2, 100, date(2026, 8, 6), 5, "20.000000")

    # Order 1: ordered earliest (Aug 1), but shipped LAST (Aug 10 08:00:00).
    _add_order(
        db,
        1,
        order_no="SO-EARLY-ORDER-LATE-SHIP",
        order_date=date(2026, 8, 1),
        ship_date=date(2026, 8, 10),
        lines=[(100, "SKU-A", 2)],
        raw_31_json={"货品级发货时间": "2026-08-10 08:00:00"},
    )
    # Order 2: shipped Aug 5 14:30:00
    _add_order(
        db,
        2,
        order_no="SO-AUG05-PM",
        order_date=date(2026, 8, 4),
        ship_date=date(2026, 8, 5),
        lines=[(100, "SKU-A", 1)],
        raw_31_json={"货品级发货时间": "2026-08-05 14:30:00"},
    )
    # Order 3: shipped Aug 5 9:05:00 (non-zero-padded timestamp -> must sort BEFORE 14:30:00!)
    _add_order(
        db,
        3,
        order_no="SO-AUG05-AM",
        order_date=date(2026, 8, 5),
        ship_date=date(2026, 8, 5),
        lines=[(100, "SKU-A", 1)],
        raw_31_json={"货品级发货时间": "2026/8/5 9:05:00"},
    )
    # Order 4: missing ship_date & raw ship time -> falls back to order_date (Aug 3 11:00:00) -> FIRST!
    _add_order(
        db,
        4,
        order_no="SO-FALLBACK-AUG03",
        order_date=date(2026, 8, 3),
        ship_date=None,
        lines=[(100, "SKU-A", 1)],
        raw_31_json={"下单时间": "2026-08-03 11:00:00"},
    )
    db.commit()

    res = dispatch_sales_orders(
        db,
        SalesDispatchBatchRequest(
            entity_id=1,
            warehouse_id=1,
            dispatch_mode="ship_time",
            use_order_quantity=True,
        ),
        actor,
    )
    assert res.dispatch_mode == "ship_time"
    assert res.dispatched_count == 4
    assert [d.order_no for d in res.dispatches] == [
        "SO-FALLBACK-AUG03",
        "SO-AUG05-AM",
        "SO-AUG05-PM",
        "SO-EARLY-ORDER-LATE-SHIP",
    ]
    # First 3 orders (qty 1+1+1 = 3) consume Lot 1 (cost 10 each); last order (qty 2, Aug 10) consumes Lot 2 (cost 20 each = 40).
    assert [d.total_cogs_cost for d in res.dispatches] == ["10.00", "10.00", "10.00", "40.00"]
    assert db.get(InventoryLot, 1).remaining_qty == Decimal("0")
    assert db.get(InventoryLot, 2).remaining_qty == Decimal("3")


def test_ship_time_cursor_batching_no_duplicates_no_misses():
    db, actor = _make_db()
    _add_item(db, 100, "SKU-A")
    _add_lot(db, 1, 100, date(2026, 8, 1), 50, "10.000000")

    # Deliberately create IDs out of ship_time order, including identical timestamps on the same day.
    specs = [
        (10, "SO-10", date(2026, 8, 1), date(2026, 8, 5), {"货品级发货时间": "2026-08-05 14:00:00"}),
        (20, "SO-20", date(2026, 8, 2), date(2026, 8, 5), {"货品级发货时间": "2026-08-05 09:00:00"}),
        (30, "SO-30", date(2026, 8, 2), date(2026, 8, 5), {"货品级发货时间": "2026-08-05 09:00:00"}),
        (40, "SO-40", date(2026, 8, 1), date(2026, 8, 5), {"货品级发货时间": "2026-08-05 16:00:00"}),
        (50, "SO-50", date(2026, 8, 4), None, {}),
        (60, "SO-60", date(2026, 8, 3), date(2026, 8, 6), {"发货时间": "2026-08-06 08:15:30"}),
        (70, "SO-70", date(2026, 8, 3), date(2026, 8, 5), {}),  # date-only -> 2026-08-05T00:00:00
    ]
    for oid, ono, odate, sdate, raw in specs:
        _add_order(db, oid, order_no=ono, order_date=odate, ship_date=sdate, lines=[(100, "SKU-A", 1)], raw_31_json=raw)
    db.commit()

    expected_order = ["SO-50", "SO-70", "SO-20", "SO-30", "SO-10", "SO-40", "SO-60"]
    collected: list[str] = []
    cursor_date = None
    cursor_ship_time = None
    cursor_id = None
    rem_history: list[int] = []

    for _ in range(10):
        res = dispatch_sales_orders(
            db,
            SalesDispatchBatchRequest(
                entity_id=1,
                warehouse_id=1,
                dispatch_mode="ship_time",
                use_order_quantity=True,
                max_orders=2,
                after_order_date=cursor_date,
                after_ship_time=cursor_ship_time,
                after_order_id=cursor_id,
            ),
            actor,
        )
        collected.extend(d.order_no for d in res.dispatches)
        rem_history.append(res.remaining_pending_count)
        if res.remaining_pending_count <= 0:
            break
        assert res.next_cursor_ship_time is not None
        assert res.next_cursor_id is not None
        cursor_date = res.next_cursor_date
        cursor_ship_time = res.next_cursor_ship_time
        cursor_id = res.next_cursor_id

    assert collected == expected_order
    assert rem_history == [5, 3, 1, 0]
    assert db.get(InventoryLot, 1).remaining_qty == Decimal("43")


def test_ship_time_skips_shortage_orders_dispatches_in_stock_and_summarizes_shortages():
    """Boss's live 8086 scenario: SKU 2020240528006 needs 79, has 76 (short 3).
    Earlier-shipped orders consume all 76; later-shipped short orders are atomically skipped
    while other in-stock SKUs continue dispatching in strict ship_time order with accurate shortage_summary.
    """
    db, actor = _make_db()
    _add_item(db, 100, "2020240528006", "挂耳咖啡礼盒")
    _add_item(db, 101, "SKU-IN-STOCK", "美式黑咖啡")
    _add_item(db, 102, "SKU-LATE-LOT", "冷萃浓缩液")
    _add_lot(db, 1, 100, date(2026, 8, 1), 76, "10.000000")
    _add_lot(db, 2, 101, date(2026, 8, 1), 50, "8.000000")
    # SKU-LATE-LOT only arrives Aug 20 (after Aug 5 ship date)
    _add_lot(db, 3, 102, date(2026, 8, 20), 10, "15.000000")

    # 1 & 2: earliest shipped orders consume 40 + 36 = 76 of 2020240528006
    _add_order(
        db, 1, order_no="SO-1", order_date=date(2026, 8, 1), ship_date=date(2026, 8, 2),
        lines=[(100, "2020240528006", 40)], raw_31_json={"货品级发货时间": "2026-08-02 09:00:00"},
    )
    _add_order(
        db, 2, order_no="SO-2", order_date=date(2026, 8, 1), ship_date=date(2026, 8, 2),
        lines=[(100, "2020240528006", 36)], raw_31_json={"货品级发货时间": "2026-08-02 10:00:00"},
    )
    # 3: later-shipped order needs 2 of 2020240528006 -> stock now 0 -> must skip atomically
    _add_order(
        db, 3, order_no="SO-3-SHORT", order_date=date(2026, 8, 2), ship_date=date(2026, 8, 3),
        lines=[(100, "2020240528006", 2)], raw_31_json={"货品级发货时间": "2026-08-03 09:00:00"},
    )
    # 4: multi-line order with SKU-IN-STOCK (5) + 2020240528006 (1) -> must skip ENTIRE order without touching SKU-IN-STOCK!
    _add_order(
        db, 4, order_no="SO-4-MULTI-SHORT", order_date=date(2026, 8, 2), ship_date=date(2026, 8, 4),
        lines=[(101, "SKU-IN-STOCK", 5), (100, "2020240528006", 1)], raw_31_json={"货品级发货时间": "2026-08-04 09:00:00"},
    )
    # 5: in-stock SKU-IN-STOCK order shipped even later -> MUST still dispatch!
    _add_order(
        db, 5, order_no="SO-5-OK", order_date=date(2026, 8, 3), ship_date=date(2026, 8, 5),
        lines=[(101, "SKU-IN-STOCK", 6)], raw_31_json={"货品级发货时间": "2026-08-05 08:00:00"},
    )
    # 6: date mismatch (ship Aug 5, lot arrives Aug 20) -> must skip with has_date_mismatch=True
    _add_order(
        db, 6, order_no="SO-6-DATE-MISMATCH", order_date=date(2026, 8, 3), ship_date=date(2026, 8, 5),
        lines=[(102, "SKU-LATE-LOT", 4)], raw_31_json={"货品级发货时间": "2026-08-05 09:00:00"},
    )
    db.commit()

    res = dispatch_sales_orders(
        db,
        SalesDispatchBatchRequest(
            entity_id=1,
            warehouse_id=1,
            dispatch_mode="ship_time",
            use_order_quantity=True,
        ),
        actor,
    )
    assert res.dispatch_mode == "ship_time"
    assert res.dispatched_count == 3
    assert [d.order_no for d in res.dispatches] == ["SO-1", "SO-2", "SO-5-OK"]
    assert res.skipped_count == 3
    assert res.skipped_insufficient_count == 3
    assert set(res.skipped_order_ids) == {3, 4, 6}
    assert res.negative_stock_orders == 0

    # Verify inventory balances: Lot 1 depleted cleanly to 0; Lot 2 only deducted 6 (not 5 from skipped SO-4); Lot 3 untouched
    assert db.get(InventoryLot, 1).remaining_qty == Decimal("0")
    assert db.get(InventoryLot, 2).remaining_qty == Decimal("44")
    assert db.get(InventoryLot, 3).remaining_qty == Decimal("10")

    # Skipped orders stay pending with zero movements and untouched actual_outbound_qty
    for skipped_id in (3, 4, 6):
        assert db.get(SalesOrderLedger, skipped_id).dispatch_status == "pending"
        lines = db.scalars(select(SalesOrderLedgerLine).where(SalesOrderLedgerLine.sales_order_id == skipped_id)).all()
        assert all(ln.actual_outbound_qty == Decimal("0") for ln in lines)
        assert db.scalars(select(InventoryMovement).where(InventoryMovement.source_id == str(skipped_id))).all() == []

    # Verify shortage_summary accuracy
    by_sku = {row.sku_code: row for row in res.shortage_summary}
    assert set(by_sku.keys()) == {"2020240528006", "SKU-LATE-LOT"}
    s_box = by_sku["2020240528006"]
    assert s_box.item_name == "挂耳咖啡礼盒"
    assert s_box.skipped_order_count == 2
    assert s_box.needed_qty == "3"
    assert s_box.available_qty == "0"
    assert s_box.short_qty == "3"
    assert s_box.has_date_mismatch is False

    s_late = by_sku["SKU-LATE-LOT"]
    assert s_late.skipped_order_count == 1
    assert s_late.needed_qty == "4"
    assert s_late.available_qty == "10"
    assert s_late.short_qty == "4"
    assert s_late.has_date_mismatch is True

    # allow_negative=True must still be rejected in both new modes
    for mode in ("ship_time", "random"):
        with pytest.raises(AppError) as neg_exc:
            dispatch_sales_orders(
                db,
                SalesDispatchBatchRequest(
                    entity_id=1,
                    warehouse_id=1,
                    dispatch_mode=mode,
                    allow_negative=True,
                    use_order_quantity=True,
                ),
                actor,
            )
        assert neg_exc.value.code == "NEGATIVE_STOCK_DISABLED"


def test_ship_time_cursor_batching_with_skipped_shortage_orders_never_rescans():
    db, actor = _make_db()
    _add_item(db, 100, "SKU-SHORT", "缺货款")
    _add_item(db, 101, "SKU-OK", "充足款")
    _add_lot(db, 1, 100, date(2026, 8, 1), 1, "10.000000")
    _add_lot(db, 2, 101, date(2026, 8, 1), 20, "10.000000")

    # 6 orders in ship_time order; #2 and #4 will be skipped due to SKU-SHORT being depleted after #1
    _add_order(db, 1, order_no="SO-1", order_date=date(2026, 8, 1), ship_date=date(2026, 8, 2), lines=[(100, "SKU-SHORT", 1)], raw_31_json={"货品级发货时间": "2026-08-02 08:00:00"})
    _add_order(db, 2, order_no="SO-2-SHORT", order_date=date(2026, 8, 1), ship_date=date(2026, 8, 2), lines=[(100, "SKU-SHORT", 2)], raw_31_json={"货品级发货时间": "2026-08-02 09:00:00"})
    _add_order(db, 3, order_no="SO-3-OK", order_date=date(2026, 8, 1), ship_date=date(2026, 8, 2), lines=[(101, "SKU-OK", 2)], raw_31_json={"货品级发货时间": "2026-08-02 10:00:00"})
    _add_order(db, 4, order_no="SO-4-SHORT", order_date=date(2026, 8, 1), ship_date=date(2026, 8, 2), lines=[(100, "SKU-SHORT", 3)], raw_31_json={"货品级发货时间": "2026-08-02 11:00:00"})
    _add_order(db, 5, order_no="SO-5-OK", order_date=date(2026, 8, 1), ship_date=date(2026, 8, 3), lines=[(101, "SKU-OK", 2)], raw_31_json={"货品级发货时间": "2026-08-03 08:00:00"})
    _add_order(db, 6, order_no="SO-6-OK", order_date=date(2026, 8, 1), ship_date=date(2026, 8, 3), lines=[(101, "SKU-OK", 1)], raw_31_json={"货品级发货时间": "2026-08-03 09:00:00"})
    db.commit()

    dispatched_nos: list[str] = []
    skipped_ids: list[int] = []
    cursor_date = None
    cursor_ship_time = None
    cursor_id = None
    batches = 0

    while batches < 10:
        batches += 1
        res = dispatch_sales_orders(
            db,
            SalesDispatchBatchRequest(
                entity_id=1,
                warehouse_id=1,
                dispatch_mode="ship_time",
                use_order_quantity=True,
                max_orders=2,
                after_order_date=cursor_date,
                after_ship_time=cursor_ship_time,
                after_order_id=cursor_id,
            ),
            actor,
        )
        dispatched_nos.extend(d.order_no for d in res.dispatches)
        # Ensure skipped IDs are never re-scanned in subsequent batches
        assert set(res.skipped_order_ids).isdisjoint(set(skipped_ids))
        skipped_ids.extend(res.skipped_order_ids)
        if res.remaining_pending_count <= 0:
            break
        cursor_date = res.next_cursor_date
        cursor_ship_time = res.next_cursor_ship_time
        cursor_id = res.next_cursor_id

    assert batches == 3
    assert dispatched_nos == ["SO-1", "SO-3-OK", "SO-5-OK", "SO-6-OK"]
    assert skipped_ids == [2, 4]
    assert db.get(SalesOrderLedger, 2).dispatch_status == "pending"
    assert db.get(SalesOrderLedger, 4).dispatch_status == "pending"
    assert db.get(InventoryLot, 1).remaining_qty == Decimal("0")
    assert db.get(InventoryLot, 2).remaining_qty == Decimal("15")


def test_order_date_and_explicit_sales_order_ids_still_abort_all_or_nothing_on_shortage():
    db, actor = _make_db()
    _add_item(db, 100, "SKU-A")
    _add_lot(db, 1, 100, date(2026, 8, 1), 3, "10.000000")
    _add_order(db, 1, order_no="SO-1", order_date=date(2026, 8, 2), ship_date=date(2026, 8, 2), lines=[(100, "SKU-A", 2)])
    _add_order(db, 2, order_no="SO-2", order_date=date(2026, 8, 3), ship_date=date(2026, 8, 3), lines=[(100, "SKU-A", 2)])
    db.commit()

    # Legacy order_date mode aborts atomically
    with pytest.raises(AppError) as exc_legacy:
        dispatch_sales_orders(
            db,
            SalesDispatchBatchRequest(entity_id=1, warehouse_id=1, dispatch_mode="order_date", use_order_quantity=True),
            actor,
        )
    assert exc_legacy.value.code == "SALES_STOCK_INSUFFICIENT"
    assert db.get(SalesOrderLedger, 1).dispatch_status == "pending"
    assert db.get(InventoryLot, 1).remaining_qty == Decimal("3")

    # Explicit sales_order_ids manual/batch dispatch aborts atomically even when dispatch_mode="ship_time"
    with pytest.raises(AppError) as exc_explicit:
        dispatch_sales_orders(
            db,
            SalesDispatchBatchRequest(
                entity_id=1,
                warehouse_id=1,
                dispatch_mode="ship_time",
                sales_order_ids=[1, 2],
                use_order_quantity=True,
            ),
            actor,
        )
    assert exc_explicit.value.code == "SALES_STOCK_INSUFFICIENT"
    assert db.get(SalesOrderLedger, 1).dispatch_status == "pending"
    assert db.get(SalesOrderLedger, 2).dispatch_status == "pending"
    assert db.get(InventoryLot, 1).remaining_qty == Decimal("3")


def test_random_dispatch_skips_shortage_future_lot_and_multiline_atomically():
    db, actor = _make_db()
    _add_item(db, 100, "SKU-OK")
    _add_item(db, 101, "SKU-EMPTY")
    _add_item(db, 102, "SKU-LATE")
    # SKU-OK has 5 units received Jul 1
    _add_lot(db, 1, 100, date(2026, 7, 1), 5, "12.000000")
    # SKU-LATE has 10 units received Aug 20 (later than order's Aug 5 ship date)
    _add_lot(db, 2, 102, date(2026, 8, 20), 10, "15.000000")

    # 1: Dispatchable in open period (qty 2 of SKU-OK)
    _add_order(db, 1, order_no="SO-OK-OPEN", order_date=date(2026, 8, 5), ship_date=date(2026, 8, 5), lines=[(100, "SKU-OK", 2)])
    # 2: Out of stock (SKU-EMPTY)
    _add_order(db, 2, order_no="SO-EMPTY", order_date=date(2026, 8, 5), ship_date=date(2026, 8, 5), lines=[(101, "SKU-EMPTY", 1)])
    # 3: Receipt date (Aug 20) > dispatch date (Aug 5)
    _add_order(db, 3, order_no="SO-LATE-LOT", order_date=date(2026, 8, 5), ship_date=date(2026, 8, 5), lines=[(102, "SKU-LATE", 1)])
    # 4: Multi-line partial shortage (Line 1 SKU-OK available, Line 2 SKU-EMPTY missing) -> must NOT deduct Line 1!
    _add_order(
        db,
        4,
        order_no="SO-MULTILINE-SHORT",
        order_date=date(2026, 8, 6),
        ship_date=date(2026, 8, 6),
        lines=[(100, "SKU-OK", 1), (101, "SKU-EMPTY", 1)],
    )
    # 5: Same SKU across 2 lines totaling 6 (> 5 total stock) -> must skip atomically!
    _add_order(
        db,
        5,
        order_no="SO-SAME-SKU-OVER",
        order_date=date(2026, 8, 6),
        ship_date=date(2026, 8, 6),
        lines=[(100, "SKU-OK", 3), (100, "SKU-OK", 3)],
    )
    # 6: Dispatchable in closed period 2026-07 (qty 2 of SKU-OK) -> deducts stock, skips GL
    _add_order(db, 6, order_no="SO-OK-CLOSED", order_date=date(2026, 7, 15), ship_date=date(2026, 7, 15), lines=[(100, "SKU-OK", 2)])
    db.commit()

    res = dispatch_sales_orders(
        db,
        SalesDispatchBatchRequest(
            entity_id=1,
            warehouse_id=1,
            dispatch_mode="random",
            random_seed=42,
            use_order_quantity=True,
        ),
        actor,
    )
    assert res.dispatch_mode == "random"
    assert res.random_seed_used == 42
    assert res.dispatched_count == 2
    assert res.skipped_count == 4
    assert res.skipped_insufficient_count == 4
    assert set(res.skipped_order_ids) == {2, 3, 4, 5}
    assert res.remaining_pending_count == 0
    assert res.gl_skipped_closed_orders == 1
    assert set(d.order_no for d in res.dispatches) == {"SO-OK-OPEN", "SO-OK-CLOSED"}
    assert Decimal(res.total_cogs_cost) == Decimal("48.00")
    shortage_by_sku = {s.sku_code: s for s in res.shortage_summary}
    assert set(shortage_by_sku.keys()) == {"SKU-EMPTY", "SKU-LATE", "SKU-OK"}
    assert shortage_by_sku["SKU-EMPTY"].skipped_order_count == 2
    assert shortage_by_sku["SKU-EMPTY"].needed_qty == "2"
    assert shortage_by_sku["SKU-EMPTY"].available_qty == "0"
    assert shortage_by_sku["SKU-EMPTY"].short_qty == "2"
    assert shortage_by_sku["SKU-LATE"].has_date_mismatch is True
    assert shortage_by_sku["SKU-LATE"].short_qty == "1"
    assert shortage_by_sku["SKU-OK"].skipped_order_count == 1
    assert shortage_by_sku["SKU-OK"].needed_qty == "6"
    assert shortage_by_sku["SKU-OK"].available_qty == "1"
    assert shortage_by_sku["SKU-OK"].short_qty == "5"

    # Remaining stock must be 5 - 2 - 2 = 1 (never negative, no leaked deduction from skipped multi-line order 4)
    assert db.get(InventoryLot, 1).remaining_qty == Decimal("1")
    assert db.get(InventoryLot, 2).remaining_qty == Decimal("10")

    # Skipped orders stay pending with untouched actual_outbound_qty=0 and zero InventoryMovement
    for skipped_id in (2, 3, 4, 5):
        so = db.get(SalesOrderLedger, skipped_id)
        assert so.dispatch_status == "pending"
        lines = db.scalars(select(SalesOrderLedgerLine).where(SalesOrderLedgerLine.sales_order_id == skipped_id)).all()
        assert all(ln.actual_outbound_qty == Decimal("0") for ln in lines)
        mvs = db.scalars(select(InventoryMovement).where(InventoryMovement.source_id == str(skipped_id))).all()
        assert mvs == []


def test_random_dispatch_seed_variation_target_cap_and_multibatch_exclude():
    # Verify different seeds produce different orderings
    order_seqs: list[list[str]] = []
    for seed in (101, 202):
        db, actor = _make_db()
        _add_item(db, 100, "SKU-A")
        _add_lot(db, 1, 100, date(2026, 8, 1), 100, "10.000000")
        for i in range(1, 11):
            _add_order(
                db,
                i,
                order_no=f"SO-{i:02d}",
                order_date=date(2026, 8, 5),
                ship_date=date(2026, 8, 5),
                lines=[(100, "SKU-A", 1)],
            )
        db.commit()
        res = dispatch_sales_orders(
            db,
            SalesDispatchBatchRequest(
                entity_id=1,
                warehouse_id=1,
                dispatch_mode="random",
                random_seed=seed,
                use_order_quantity=True,
            ),
            actor,
        )
        order_seqs.append([d.order_no for d in res.dispatches])
    assert order_seqs[0] != order_seqs[1]
    assert set(order_seqs[0]) == set(order_seqs[1])

    # Multi-batch random dispatch with target_dispatch_count cap = 3 across 10 orders (6 dispatchable, 4 empty)
    db, actor = _make_db()
    _add_item(db, 100, "SKU-OK")
    _add_item(db, 101, "SKU-EMPTY")
    _add_lot(db, 1, 100, date(2026, 8, 1), 50, "10.000000")
    for i in range(1, 11):
        item_id, sku = (100, "SKU-OK") if i <= 6 else (101, "SKU-EMPTY")
        _add_order(
            db,
            i,
            order_no=f"SO-{i:02d}",
            order_date=date(2026, 8, 5),
            ship_date=date(2026, 8, 5),
            lines=[(item_id, sku, 1)],
        )
    db.commit()

    target_cap = 3
    dispatched_nos: list[str] = []
    excluded_ids: list[int] = []
    batches = 0
    while len(dispatched_nos) < target_cap and batches < 10:
        batches += 1
        res = dispatch_sales_orders(
            db,
            SalesDispatchBatchRequest(
                entity_id=1,
                warehouse_id=1,
                dispatch_mode="random",
                random_seed=777,
                exclude_order_ids=excluded_ids,
                max_orders=2,
                target_dispatch_count=target_cap - len(dispatched_nos),
                use_order_quantity=True,
            ),
            actor,
        )
        dispatched_nos.extend(d.order_no for d in res.dispatches)
        # Ensure no previously excluded ID is ever re-scanned
        assert set(res.skipped_order_ids).isdisjoint(set(excluded_ids))
        excluded_ids.extend(res.skipped_order_ids)
        if res.remaining_pending_count <= 0:
            break

    assert len(dispatched_nos) == 3
    assert len(set(dispatched_nos)) == 3
    assert db.get(InventoryLot, 1).remaining_qty == Decimal("47")

    # Continue draining remaining orders without cap until remaining_pending_count == 0
    while True:
        res = dispatch_sales_orders(
            db,
            SalesDispatchBatchRequest(
                entity_id=1,
                warehouse_id=1,
                dispatch_mode="random",
                random_seed=777,
                exclude_order_ids=excluded_ids,
                max_orders=3,
                use_order_quantity=True,
            ),
            actor,
        )
        dispatched_nos.extend(d.order_no for d in res.dispatches)
        assert set(res.skipped_order_ids).isdisjoint(set(excluded_ids))
        excluded_ids.extend(res.skipped_order_ids)
        if res.remaining_pending_count <= 0:
            break

    assert len(dispatched_nos) == 6
    assert set(dispatched_nos) == {f"SO-{i:02d}" for i in range(1, 7)}
    assert set(excluded_ids) == {7, 8, 9, 10}
    assert db.get(InventoryLot, 1).remaining_qty == Decimal("44")


def test_default_order_date_mode_remains_backwards_compatible():
    db, actor = _make_db()
    _add_item(db, 100, "SKU-A")
    _add_lot(db, 1, 100, date(2026, 8, 1), 10, "10.000000")
    # Order 1 has earlier order_date (Aug 1) but later ship_date (Aug 8)
    _add_order(db, 1, order_no="SO-ORD-1", order_date=date(2026, 8, 1), ship_date=date(2026, 8, 8), lines=[(100, "SKU-A", 1)])
    # Order 2 has later order_date (Aug 2) but earlier ship_date (Aug 3)
    _add_order(db, 2, order_no="SO-ORD-2", order_date=date(2026, 8, 2), ship_date=date(2026, 8, 3), lines=[(100, "SKU-A", 1)])
    db.commit()

    res = dispatch_sales_orders(
        db,
        SalesDispatchBatchRequest(entity_id=1, warehouse_id=1, use_order_quantity=True),
        actor,
    )
    assert res.dispatch_mode == "order_date"
    assert [d.order_no for d in res.dispatches] == ["SO-ORD-1", "SO-ORD-2"]


def test_random_mode_skips_closing_pending_and_explicit_zero_and_runs_o1_selects():
    db, actor = _make_db()
    db.add(AccountingPeriod(entity_id=1, period_ym="2026-09", status="closing_pending"))
    _add_item(db, 100, "SKU-A")
    _add_lot(db, 1, 100, date(2026, 7, 1), 100, "10.000000")

    # 15 normal orders in open period 2026-08
    for i in range(1, 16):
        _add_order(
            db,
            i,
            order_no=f"SO-OPEN-{i:02d}",
            order_date=date(2026, 8, 5),
            ship_date=date(2026, 8, 5),
            lines=[(100, "SKU-A", 1)],
        )
    # 16: closing_pending period -> must skip safely in random mode
    _add_order(
        db,
        16,
        order_no="SO-CLOSING-PENDING",
        order_date=date(2026, 9, 2),
        ship_date=date(2026, 9, 2),
        lines=[(100, "SKU-A", 1)],
    )
    # 17: explicit zero outbound qty in raw_31_json -> must skip without counting as stock shortage
    _add_order(
        db,
        17,
        order_no="SO-ZERO-OUT",
        order_date=date(2026, 8, 5),
        ship_date=date(2026, 8, 5),
        lines=[(100, "SKU-A", 1)],
        raw_31_json={"实际出库数量": "0"},
    )
    db.commit()

    selects: list[str] = []

    def _on_sql(_conn, _cursor, stmt, _params, _ctx, _execmany):
        if stmt.lstrip().upper().startswith("SELECT"):
            selects.append(stmt)

    event.listen(db.get_bind(), "before_cursor_execute", _on_sql)
    try:
        res = dispatch_sales_orders(
            db,
            SalesDispatchBatchRequest(
                entity_id=1,
                warehouse_id=1,
                dispatch_mode="random",
                random_seed=99,
                use_order_quantity=True,
            ),
            actor,
        )
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", _on_sql)

    assert res.dispatched_count == 15
    assert res.skipped_count == 2
    assert res.skipped_insufficient_count == 1
    assert set(res.skipped_order_ids) == {16, 17}
    assert db.get(SalesOrderLedger, 16).dispatch_status == "pending"
    assert db.get(SalesOrderLedger, 17).dispatch_status == "pending"
    assert len(selects) <= 18, f"Expected O(1) SELECTs for random mode, got {len(selects)}"


def test_ship_time_mode_runs_o1_selects_and_uses_raw_ship_time_when_ship_date_null():
    db, actor = _make_db()
    _add_item(db, 100, "SKU-A")
    _add_lot(db, 1, 100, date(2026, 8, 1), 100, "10.000000")
    for i in range(1, 21):
        _add_order(
            db,
            i,
            order_no=f"SO-ST-{i:02d}",
            order_date=date(2026, 8, 1),
            ship_date=None if i == 1 else date(2026, 8, 5),
            lines=[(100, "SKU-A", 1)],
            raw_31_json={"货品级发货时间": f"2026-08-05 10:{20 - i:02d}:00"},
        )
    db.commit()

    selects: list[str] = []

    def _on_sql(_conn, _cursor, stmt, _params, _ctx, _execmany):
        if stmt.lstrip().upper().startswith("SELECT"):
            selects.append(stmt)

    event.listen(db.get_bind(), "before_cursor_execute", _on_sql)
    try:
        res = dispatch_sales_orders(
            db,
            SalesDispatchBatchRequest(
                entity_id=1,
                warehouse_id=1,
                dispatch_mode="ship_time",
                use_order_quantity=True,
            ),
            actor,
        )
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", _on_sql)

    assert res.dispatched_count == 20
    # Order 20 has 10:00:00, ..., Order 1 (with ship_date=None but raw 货品级发货时间 10:19:00) is LAST!
    assert [d.order_no for d in res.dispatches] == [f"SO-ST-{i:02d}" for i in range(20, 0, -1)]
    assert len(selects) <= 20, f"Expected O(1) SELECTs for ship_time mode, got {len(selects)}"

