"""Stage 4: L4 coffee procurement, warehouses, items/consumables, packaging BOMs, FIFO (with negative outbound support) & stocktakes.

Revision ID: 0008_stage4_l4_coffee_inventory
Revises: 0007_user_table_preferences
Create Date: 2026-12-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008_stage4_l4_coffee_inventory"
down_revision = "0007_user_table_preferences"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. warehouses
    op.create_table(
        "warehouses",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("code", sa.String(length=48), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("warehouse_type", sa.String(length=24), nullable=False, server_default="owned"),
        sa.Column("is_sellable", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("entity_id", "code", name="uq_warehouses_entity_code"),
        sa.CheckConstraint("warehouse_type IN ('owned', 'factory', 'consignment', 'b2c')", name="ck_warehouses_type_valid"),
    )
    op.create_index("ix_warehouses_entity_id", "warehouses", ["entity_id"])

    # 2. items (finished coffee goods & consumables)
    op.create_table(
        "items",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("sku_code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("item_type", sa.String(length=20), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("uom_code", sa.String(length=16), sa.ForeignKey("uoms.code"), nullable=False, server_default="PCS"),
        sa.Column("barcode", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("packaging_mode", sa.String(length=16), nullable=False, server_default="bom"),
        sa.Column("latest_purchase_unit_cost", sa.Numeric(20, 6), nullable=False, server_default="0"),
        sa.Column("safety_stock_qty", sa.Numeric(18, 4), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("entity_id", "sku_code", name="uq_items_entity_sku"),
        sa.CheckConstraint("item_type IN ('finished', 'consumable')", name="ck_items_type_valid"),
        sa.CheckConstraint("packaging_mode IN ('bom', 'none')", name="ck_items_pkg_mode_valid"),
        sa.CheckConstraint("latest_purchase_unit_cost >= 0", name="ck_items_cost_nonneg"),
    )
    op.create_index("ix_items_entity_type", "items", ["entity_id", "item_type"])

    # 3. item_external_mappings
    op.create_table(
        "item_external_mappings",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("item_id", sa.BigInteger(), sa.ForeignKey("items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("external_system", sa.String(length=40), nullable=False),
        sa.Column("external_sku", sa.String(length=128), nullable=False),
        sa.Column("external_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("entity_id", "external_system", "external_sku", name="uq_item_ext_map_sku"),
    )

    # 4. packaging_boms (finished -> consumable)
    op.create_table(
        "packaging_boms",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("finished_item_id", sa.BigInteger(), sa.ForeignKey("items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("consumable_item_id", sa.BigInteger(), sa.ForeignKey("items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("qty_per_unit", sa.Numeric(18, 4), nullable=False, server_default="1"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("finished_item_id", "consumable_item_id", name="uq_packaging_bom_pair"),
        sa.CheckConstraint("qty_per_unit > 0", name="ck_packaging_bom_qty_pos"),
    )

    # 5. purchase_orders & purchase_order_lines (cost source of truth)
    op.create_table(
        "purchase_orders",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("po_no", sa.String(length=48), nullable=False, unique=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("supplier_party_id", sa.BigInteger(), sa.ForeignKey("parties.id"), nullable=False),
        sa.Column("order_date", sa.Date(), nullable=False),
        sa.Column("expected_date", sa.Date(), nullable=True),
        sa.Column("currency_code", sa.String(length=3), sa.ForeignKey("currencies.code"), nullable=False, server_default="CNY"),
        sa.Column("exchange_rate", sa.Numeric(20, 8), nullable=False, server_default="1"),
        sa.Column("total_goods_amount", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("total_extra_cost", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="confirmed"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('draft', 'confirmed', 'partial_received', 'received', 'cancelled')", name="ck_po_status_valid"),
        sa.CheckConstraint("exchange_rate > 0", name="ck_po_rate_pos"),
    )
    op.create_index("ix_purchase_orders_entity", "purchase_orders", ["entity_id", "order_date"])

    op.create_table(
        "purchase_order_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("po_id", sa.BigInteger(), sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), sa.ForeignKey("items.id"), nullable=False),
        sa.Column("qty_ordered", sa.Numeric(18, 4), nullable=False),
        sa.Column("qty_received", sa.Numeric(18, 4), nullable=False, server_default="0"),
        sa.Column("unit_price_excl_tax", sa.Numeric(20, 6), nullable=False),
        sa.Column("tax_rate", sa.Numeric(10, 6), nullable=False, server_default="0.130000"),
        sa.Column("allocated_extra_cost", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("effective_unit_cost", sa.Numeric(20, 6), nullable=False),
        sa.Column("line_amount_excl_tax", sa.Numeric(20, 4), nullable=False),
        sa.UniqueConstraint("po_id", "line_no", name="uq_po_lines_no"),
        sa.CheckConstraint("qty_ordered > 0 AND qty_received >= 0", name="ck_po_lines_qty"),
        sa.CheckConstraint("unit_price_excl_tax >= 0 AND effective_unit_cost >= 0", name="ck_po_lines_price"),
    )
    op.create_index("ix_po_lines_po_id", "purchase_order_lines", ["po_id"])

    # 6. purchase_cost_allocations (capitalizable freight / customs allocated to PO lines)
    op.create_table(
        "purchase_cost_allocations",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("po_id", sa.BigInteger(), sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("cost_type", sa.String(length=32), nullable=False, server_default="freight"),
        sa.Column("amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("allocation_method", sa.String(length=20), nullable=False, server_default="by_amount"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("amount > 0", name="ck_po_cost_alloc_amt_pos"),
        sa.CheckConstraint("allocation_method IN ('by_amount', 'by_qty')", name="ck_po_cost_alloc_method"),
    )

    # 7. goods_receipts & goods_receipt_lines
    op.create_table(
        "goods_receipts",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("receipt_no", sa.String(length=48), nullable=False, unique=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("po_id", sa.BigInteger(), sa.ForeignKey("purchase_orders.id"), nullable=False),
        sa.Column("warehouse_id", sa.BigInteger(), sa.ForeignKey("warehouses.id"), nullable=False),
        sa.Column("receipt_date", sa.Date(), nullable=False),
        sa.Column("period_ym", sa.String(length=7), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="posted"),
        sa.Column("subledger_item_id", sa.BigInteger(), sa.ForeignKey("subledger_items.id"), nullable=True),
        sa.Column("journal_entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("packaging_journal_entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("evidence_file_id", sa.BigInteger(), sa.ForeignKey("evidence_files.id"), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "goods_receipt_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("receipt_id", sa.BigInteger(), sa.ForeignKey("goods_receipts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("po_line_id", sa.BigInteger(), sa.ForeignKey("purchase_order_lines.id"), nullable=False),
        sa.Column("item_id", sa.BigInteger(), sa.ForeignKey("items.id"), nullable=False),
        sa.Column("qty_received", sa.Numeric(18, 4), nullable=False),
        sa.Column("unit_cost", sa.Numeric(20, 6), nullable=False),
        sa.Column("line_cost_total", sa.Numeric(20, 4), nullable=False),
        sa.UniqueConstraint("receipt_id", "line_no", name="uq_gr_lines_no"),
        sa.CheckConstraint("qty_received > 0", name="ck_gr_lines_qty_pos"),
    )

    # 8. inventory_lots (immutable FIFO cost layers)
    op.create_table(
        "inventory_lots",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("lot_no", sa.String(length=48), nullable=False, unique=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("warehouse_id", sa.BigInteger(), sa.ForeignKey("warehouses.id"), nullable=False),
        sa.Column("item_id", sa.BigInteger(), sa.ForeignKey("items.id"), nullable=False),
        sa.Column("receipt_date", sa.Date(), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False, server_default="goods_receipt"),
        sa.Column("source_id", sa.String(length=64), nullable=True),
        sa.Column("unit_cost", sa.Numeric(20, 6), nullable=False),
        sa.Column("original_qty", sa.Numeric(18, 4), nullable=False),
        sa.Column("remaining_qty", sa.Numeric(18, 4), nullable=False),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("original_qty > 0", name="ck_inv_lots_orig_pos"),
        sa.CheckConstraint("remaining_qty >= 0 AND remaining_qty <= original_qty", name="ck_inv_lots_rem_range"),
        sa.CheckConstraint("unit_cost >= 0", name="ck_inv_lots_cost_nonneg"),
    )
    op.create_index("ix_inv_lots_fifo", "inventory_lots", ["entity_id", "warehouse_id", "item_id", "receipt_date", "id"])

    # 9. inventory_movements (append-only; supports negative stock outbound!)
    op.create_table(
        "inventory_movements",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("movement_no", sa.String(length=48), nullable=False, unique=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("warehouse_id", sa.BigInteger(), sa.ForeignKey("warehouses.id"), nullable=False),
        sa.Column("item_id", sa.BigInteger(), sa.ForeignKey("items.id"), nullable=False),
        sa.Column("movement_date", sa.Date(), nullable=False),
        sa.Column("movement_type", sa.String(length=32), nullable=False),
        sa.Column("qty_delta", sa.Numeric(18, 4), nullable=False),
        sa.Column("unit_cost", sa.Numeric(20, 6), nullable=False, server_default="0"),
        sa.Column("total_cost", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("shortage_qty", sa.Numeric(18, 4), nullable=False, server_default="0"),
        sa.Column("is_negative_stock", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("source_type", sa.String(length=32), nullable=True),
        sa.Column("source_id", sa.String(length=64), nullable=True),
        sa.Column("journal_entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "movement_type IN ('purchase_in', 'outbound', 'packaging_use', 'stocktake_gain', 'stocktake_loss', 'transfer_in', 'transfer_out')",
            name="ck_inv_movements_type_valid",
        ),
    )
    op.create_index("ix_inv_movements_wh_item", "inventory_movements", ["warehouse_id", "item_id", "movement_date"])

    # 10. fifo_consumptions
    op.create_table(
        "fifo_consumptions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("movement_id", sa.BigInteger(), sa.ForeignKey("inventory_movements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("lot_id", sa.BigInteger(), sa.ForeignKey("inventory_lots.id"), nullable=False),
        sa.Column("qty_consumed", sa.Numeric(18, 4), nullable=False),
        sa.Column("unit_cost", sa.Numeric(20, 6), nullable=False),
        sa.Column("cost_total", sa.Numeric(20, 4), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("qty_consumed > 0", name="ck_fifo_cons_qty_pos"),
    )

    # 11. stocktakes & stocktake_lines
    op.create_table(
        "stocktakes",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("stocktake_no", sa.String(length=48), nullable=False, unique=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("warehouse_id", sa.BigInteger(), sa.ForeignKey("warehouses.id"), nullable=False),
        sa.Column("stocktake_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="draft"),
        sa.Column("journal_entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("confirmed_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('draft', 'confirmed')", name="ck_stocktakes_status_valid"),
    )

    op.create_table(
        "stocktake_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("stocktake_id", sa.BigInteger(), sa.ForeignKey("stocktakes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("item_id", sa.BigInteger(), sa.ForeignKey("items.id"), nullable=False),
        sa.Column("book_qty", sa.Numeric(18, 4), nullable=False),
        sa.Column("actual_qty", sa.Numeric(18, 4), nullable=False),
        sa.Column("diff_qty", sa.Numeric(18, 4), nullable=False),
        sa.Column("unit_cost", sa.Numeric(20, 6), nullable=False, server_default="0"),
        sa.Column("diff_cost", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.UniqueConstraint("stocktake_id", "item_id", name="uq_stocktake_line_item"),
    )


def downgrade() -> None:
    op.drop_table("stocktake_lines")
    op.drop_table("stocktakes")
    op.drop_table("fifo_consumptions")
    op.drop_table("inventory_movements")
    op.drop_table("inventory_lots")
    op.drop_table("goods_receipt_lines")
    op.drop_table("goods_receipts")
    op.drop_table("purchase_cost_allocations")
    op.drop_table("purchase_order_lines")
    op.drop_table("purchase_orders")
    op.drop_table("packaging_boms")
    op.drop_table("item_external_mappings")
    op.drop_table("items")
    op.drop_table("warehouses")
