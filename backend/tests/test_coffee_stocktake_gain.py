"""盘盈统一为仅校正数量、零成本、不生成总账凭证，且零成本批次可被后续销售出库正常 FIFO 消费。"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.modules.coffee.models import InventoryLot, InventoryMovement, Stocktake, StocktakeLine
from app.modules.coffee.schemas import SalesDispatchBatchRequest, StocktakeCreateRequest, StocktakeLineIn
from app.modules.coffee.service import confirm_stocktake, create_stocktake, dispatch_sales_orders
from app.modules.ledger.models import Account, JournalEntry, JournalLine
from app.modules.coffee.models import SalesOrderLedger, SalesOrderLedgerLine

from test_coffee_logic_fixes import _make_db


def _add_accounts_and_item(db):
    StocktakeLine.__table__.create(db.get_bind(), checkfirst=True)
    db.add(Account(id=13, code="5602", name="管理费用", category="expense", normal_side="debit", is_active=True))
    from app.modules.coffee.models import Item

    db.add(
        Item(
            id=200,
            entity_id=1,
            sku_code="FG-GAIN",
            name="挂耳咖啡",
            item_type="finished",
            uom_code="PCS",
            logical_warehouse_id=1,
            latest_purchase_unit_cost=Decimal("10.000000"),
            is_active=True,
        )
    )
    db.commit()


def test_stocktake_gain_is_zero_cost_without_journal_entry_and_can_be_dispatched():
    db, actor = _make_db()
    _add_accounts_and_item(db)

    st = create_stocktake(
        db,
        StocktakeCreateRequest(
            entity_id=1,
            warehouse_id=1,
            stocktake_date=date(2026, 8, 10),
            note="实物复盘补差",
            lines=[StocktakeLineIn(item_id=200, actual_qty=Decimal("5"), reason="补差")],
        ),
        actor,
    )
    line = db.execute(select(StocktakeLine).where(StocktakeLine.stocktake_id == st.id)).scalar_one()
    assert line.diff_qty == Decimal("5")
    assert line.unit_cost == Decimal("0")
    assert line.diff_cost == Decimal("0")

    confirmed = confirm_stocktake(db, st.id, actor)
    assert confirmed.status == "confirmed"
    assert confirmed.journal_entry_id is None
    assert db.execute(select(JournalEntry)).scalars().all() == []
    assert db.execute(select(JournalLine)).scalars().all() == []

    lot = db.execute(select(InventoryLot).where(InventoryLot.source_type == "stocktake_gain")).scalar_one()
    assert lot.unit_cost == Decimal("0")
    assert lot.original_qty == Decimal("5")
    assert lot.remaining_qty == Decimal("5")
    assert lot.receipt_date == date(2026, 8, 10)

    mv = db.execute(select(InventoryMovement).where(InventoryMovement.movement_type == "stocktake_gain")).scalar_one()
    assert mv.qty_delta == Decimal("5")
    assert mv.unit_cost == Decimal("0")
    assert mv.total_cost == Decimal("0")
    assert "零成本" in mv.note

    # 后续销售出库正常 FIFO 消费零成本盘盈批次
    so = SalesOrderLedger(
        id=1,
        entity_id=1,
        order_no="SO-GAIN-1",
        order_date=date(2026, 8, 15),
        ship_date=date(2026, 8, 15),
        dispatch_status="pending",
        total_sales_amount=Decimal("90.0000"),
        source_key="k:gain:1",
        created_by=1,
    )
    db.add(so)
    db.add(
        SalesOrderLedgerLine(
            id=1,
            sales_order_id=1,
            line_no=1,
            sku_code="FG-GAIN",
            item_id=200,
            goods_name="挂耳咖啡",
            qty=Decimal("3"),
            actual_outbound_qty=Decimal("3"),
            unit_price=Decimal("30"),
            line_amount=Decimal("90"),
        )
    )
    db.commit()

    res = dispatch_sales_orders(
        db,
        SalesDispatchBatchRequest(entity_id=1, warehouse_id=1, sales_order_ids=[1], use_order_quantity=True),
        actor,
    )
    assert res.dispatched_count == 1
    assert Decimal(res.total_cogs_cost) == Decimal("0.00")
    assert res.cost_incomplete_orders == 1
    db.refresh(lot)
    assert lot.remaining_qty == Decimal("2")
    out_mv = db.execute(
        select(InventoryMovement).where(InventoryMovement.movement_type == "outbound")
    ).scalar_one()
    assert out_mv.qty_delta == Decimal("-3")
    assert out_mv.total_cost == Decimal("0")
    # 零成本出库不生成成本结转凭证
    assert db.execute(select(JournalEntry)).scalars().all() == []


def test_stocktake_loss_keeps_fifo_cost_and_journal_entry():
    db, actor = _make_db()
    _add_accounts_and_item(db)
    db.add(
        InventoryLot(
            id=10,
            entity_id=1,
            warehouse_id=1,
            item_id=200,
            lot_no="LOT-SEED",
            receipt_date=date(2026, 8, 1),
            original_qty=Decimal("4.0000"),
            remaining_qty=Decimal("4.0000"),
            unit_cost=Decimal("10.000000"),
            source_type="manual",
            source_id="seed",
            created_by=1,
        )
    )
    db.add(
        InventoryMovement(
            movement_no="MV-SEED",
            entity_id=1,
            warehouse_id=1,
            item_id=200,
            inventory_type="finished",
            movement_date=date(2026, 8, 1),
            movement_type="purchase_in",
            qty_delta=Decimal("4.0000"),
            unit_cost=Decimal("10.000000"),
            total_cost=Decimal("40.00"),
            created_by=1,
        )
    )
    db.commit()

    st = create_stocktake(
        db,
        StocktakeCreateRequest(
            entity_id=1,
            warehouse_id=1,
            stocktake_date=date(2026, 8, 10),
            note="损耗",
            lines=[StocktakeLineIn(item_id=200, actual_qty=Decimal("2"), reason="破损")],
        ),
        actor,
    )
    line = db.execute(select(StocktakeLine).where(StocktakeLine.stocktake_id == st.id)).scalar_one()
    assert line.diff_qty == Decimal("-2")
    assert line.unit_cost == Decimal("10.000000")
    assert line.diff_cost == Decimal("-20.00")

    confirmed = confirm_stocktake(db, st.id, actor)
    assert confirmed.journal_entry_id is not None
    je = db.get(JournalEntry, confirmed.journal_entry_id)
    assert je is not None
    lines = db.execute(select(JournalLine).where(JournalLine.entry_id == je.id)).scalars().all()
    assert {ln.account_id for ln in lines} == {11, 13}
    db.refresh(db.get(InventoryLot, 10))
    assert db.get(InventoryLot, 10).remaining_qty == Decimal("2.0000")
