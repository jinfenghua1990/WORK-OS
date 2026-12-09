"""Stage 5: L4 coffee 31-column sales order ledger & FIFO sales dispatches.

Revision ID: 0009_stage5_l4_coffee_sales
Revises: 0008_stage4_l4_coffee_inventory
Create Date: 2026-12-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009_stage5_l4_coffee_sales"
down_revision = "0008_stage4_l4_coffee_inventory"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. sales_order_ledger (31-column sales order facts; cost columns from CSV are strictly ignored)
    op.create_table(
        "sales_order_ledger",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("order_no", sa.String(length=64), nullable=False),
        sa.Column("platform", sa.String(length=48), nullable=False, server_default=""),
        sa.Column("shop_name", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("order_status", sa.String(length=48), nullable=False, server_default=""),
        sa.Column("order_date", sa.Date(), nullable=False),
        sa.Column("pay_date", sa.Date(), nullable=True),
        sa.Column("ship_date", sa.Date(), nullable=True),
        sa.Column("currency_code", sa.String(length=3), sa.ForeignKey("currencies.code"), nullable=False, server_default="CNY"),
        sa.Column("total_sales_amount", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("total_paid_amount", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("dispatch_status", sa.String(length=24), nullable=False, server_default="pending"),
        sa.Column("import_batch_id", sa.BigInteger(), sa.ForeignKey("import_batches.id"), nullable=True),
        sa.Column("source_system", sa.String(length=40), nullable=False, server_default="sales_ledger_31"),
        sa.Column("source_key", sa.String(length=128), nullable=False),
        sa.Column("raw_31_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("entity_id", "order_no", name="uq_sales_ledger_entity_order_no"),
        sa.UniqueConstraint("entity_id", "source_system", "source_key", name="uq_sales_ledger_source_key"),
        sa.CheckConstraint(
            "dispatch_status IN ('pending', 'dispatched', 'skipped_cancelled', 'error')",
            name="ck_sales_ledger_dispatch_status",
        ),
    )
    op.create_index("ix_sales_ledger_entity_date", "sales_order_ledger", ["entity_id", "order_date"])
    op.create_index("ix_sales_ledger_status", "sales_order_ledger", ["dispatch_status"])

    # 2. sales_order_ledger_lines (only order qty & sales facts; external cost strictly excluded)
    op.create_table(
        "sales_order_ledger_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("sales_order_id", sa.BigInteger(), sa.ForeignKey("sales_order_ledger.id", ondelete="CASCADE"), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("sku_code", sa.String(length=128), nullable=False),
        sa.Column("goods_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("item_id", sa.BigInteger(), sa.ForeignKey("items.id"), nullable=True),
        sa.Column("qty", sa.Numeric(18, 4), nullable=False),
        sa.Column("unit_price", sa.Numeric(20, 6), nullable=False, server_default="0"),
        sa.Column("line_amount", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.UniqueConstraint("sales_order_id", "line_no", name="uq_sales_ledger_lines_no"),
        sa.CheckConstraint("qty > 0", name="ck_sales_ledger_lines_qty_pos"),
    )
    op.create_index("ix_sales_ledger_lines_order_id", "sales_order_ledger_lines", ["sales_order_id"])

    # 3. sales_dispatches (actual outbound & FIFO/PO cost COGS linkage)
    op.create_table(
        "sales_dispatches",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("dispatch_no", sa.String(length=48), nullable=False, unique=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("sales_order_id", sa.BigInteger(), sa.ForeignKey("sales_order_ledger.id"), nullable=False, unique=True),
        sa.Column("warehouse_id", sa.BigInteger(), sa.ForeignKey("warehouses.id"), nullable=False),
        sa.Column("dispatch_date", sa.Date(), nullable=False),
        sa.Column("total_qty", sa.Numeric(18, 4), nullable=False, server_default="0"),
        sa.Column("total_cogs_cost", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("has_negative_stock", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("journal_entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("sales_dispatches")
    op.drop_table("sales_order_ledger_lines")
    op.drop_table("sales_order_ledger")
