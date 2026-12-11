"""Coffee direct goods receipts, purchase sources, inventory types/issues, and finance links."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0032_coffee_purchase_receipts"
down_revision = "0031_sales_actual_outbound_qty"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Expand items.item_type to support finished / gift / consumable
    op.drop_constraint("ck_items_type_valid", "items", type_="check")
    op.create_check_constraint(
        "ck_items_type_valid",
        "items",
        "item_type IN ('finished', 'gift', 'consumable')",
    )

    # 2. Lightweight platform procurement source index (NOT a traditional PO workflow)
    op.create_table(
        "purchase_sources",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("platform_code", sa.String(32), nullable=False),
        sa.Column("platform_order_no", sa.String(128), nullable=False),
        sa.Column("order_date", sa.Date(), nullable=True),
        sa.Column("paid_at", sa.Date(), nullable=True),
        sa.Column("payer_party_id", sa.BigInteger(), sa.ForeignKey("parties.id"), nullable=True),
        sa.Column("supplier_name", sa.String(200), nullable=False, server_default=""),
        sa.Column("paid_amount", sa.Numeric(20, 4), nullable=True),
        sa.Column("currency_code", sa.String(3), sa.ForeignKey("currencies.code"), nullable=False, server_default="CNY"),
        sa.Column("evidence_file_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="[]"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("entity_id", "platform_code", "platform_order_no", name="uq_purchase_sources_entity_plat_no"),
        sa.CheckConstraint("paid_amount IS NULL OR paid_amount >= 0", name="ck_purchase_sources_paid_nonneg"),
    )
    op.create_index("ix_purchase_sources_entity_id", "purchase_sources", ["entity_id"])
    op.create_index("ix_purchase_sources_order_no", "purchase_sources", ["platform_order_no"])

    # 3. Extend goods_receipts for direct receipt (po_id nullable) + ERP no + confirm/reverse audit
    op.alter_column("goods_receipts", "po_id", existing_type=sa.BigInteger(), nullable=True)
    op.add_column("goods_receipts", sa.Column("purchase_source_id", sa.BigInteger(), sa.ForeignKey("purchase_sources.id"), nullable=True))
    op.add_column("goods_receipts", sa.Column("erp_receipt_no", sa.String(64), nullable=True))
    op.add_column("goods_receipts", sa.Column("evidence_file_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="[]"))
    op.add_column("goods_receipts", sa.Column("confirmed_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True))
    op.add_column("goods_receipts", sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("goods_receipts", sa.Column("reversed_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True))
    op.add_column("goods_receipts", sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("goods_receipts", sa.Column("reverse_reason", sa.Text(), nullable=False, server_default=""))
    op.add_column("goods_receipts", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index("ix_goods_receipts_purchase_source_id", "goods_receipts", ["purchase_source_id"])
    op.create_index("ix_goods_receipts_erp_receipt_no", "goods_receipts", ["erp_receipt_no"])
    op.create_check_constraint(
        "ck_goods_receipts_status_valid",
        "goods_receipts",
        "status IN ('draft', 'posted', 'reversed')",
    )

    # 4. Extend goods_receipt_lines (po_line_id nullable + snapshots + inventory_type_snapshot)
    op.alter_column("goods_receipt_lines", "po_line_id", existing_type=sa.BigInteger(), nullable=True)
    op.add_column("goods_receipt_lines", sa.Column("sku_snapshot", sa.String(64), nullable=False, server_default=""))
    op.add_column("goods_receipt_lines", sa.Column("product_name_snapshot", sa.String(255), nullable=False, server_default=""))
    op.add_column("goods_receipt_lines", sa.Column("inventory_type_snapshot", sa.String(20), nullable=False, server_default="finished"))
    op.add_column("goods_receipt_lines", sa.Column("uom_code", sa.String(16), nullable=False, server_default="PCS"))
    op.add_column("goods_receipt_lines", sa.Column("note", sa.Text(), nullable=False, server_default=""))
    op.create_check_constraint(
        "ck_gr_lines_inv_type_valid",
        "goods_receipt_lines",
        "inventory_type_snapshot IN ('finished', 'gift', 'consumable')",
    )

    # 5. Extend inventory_lots & inventory_movements with inventory_type + idempotency
    op.add_column("inventory_lots", sa.Column("inventory_type", sa.String(20), nullable=False, server_default="finished"))
    op.create_check_constraint(
        "ck_inv_lots_type_valid",
        "inventory_lots",
        "inventory_type IN ('finished', 'gift', 'consumable')",
    )

    op.add_column("inventory_movements", sa.Column("inventory_type", sa.String(20), nullable=False, server_default="finished"))
    op.add_column("inventory_movements", sa.Column("source_line_id", sa.BigInteger(), nullable=True))
    op.add_column("inventory_movements", sa.Column("idempotency_key", sa.String(128), nullable=True))
    op.create_unique_constraint("uq_inv_movements_idempotency_key", "inventory_movements", ["idempotency_key"])
    op.create_check_constraint(
        "ck_inv_movements_inv_type_valid",
        "inventory_movements",
        "inventory_type IN ('finished', 'gift', 'consumable')",
    )
    op.drop_constraint("ck_inv_movements_type_valid", "inventory_movements", type_="check")
    op.create_check_constraint(
        "ck_inv_movements_type_valid",
        "inventory_movements",
        "movement_type IN ('purchase_in', 'outbound', 'packaging_use', 'stocktake_gain', 'stocktake_loss', 'transfer_in', 'transfer_out', 'adjustment', 'reversal')",
    )

    # 6. Simple inventory_issues table (no negative stock allowed)
    op.create_table(
        "inventory_issues",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("issue_no", sa.String(48), unique=True, nullable=False),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("warehouse_id", sa.BigInteger(), sa.ForeignKey("warehouses.id"), nullable=False),
        sa.Column("item_id", sa.BigInteger(), sa.ForeignKey("items.id"), nullable=False),
        sa.Column("inventory_type", sa.String(20), nullable=False),
        sa.Column("qty", sa.Numeric(18, 4), nullable=False),
        sa.Column("issue_date", sa.Date(), nullable=False),
        sa.Column("reason_type", sa.String(24), nullable=False, server_default="other"),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("evidence_file_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="[]"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("movement_id", sa.BigInteger(), sa.ForeignKey("inventory_movements.id"), nullable=True),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("confirmed_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("qty > 0", name="ck_inv_issues_qty_pos"),
        sa.CheckConstraint("inventory_type IN ('finished', 'gift', 'consumable')", name="ck_inv_issues_type_valid"),
        sa.CheckConstraint("reason_type IN ('sale', 'gift', 'internal_use', 'damage', 'other')", name="ck_inv_issues_reason_valid"),
        sa.CheckConstraint("status IN ('draft', 'confirmed')", name="ck_inv_issues_status_valid"),
    )
    op.create_index("ix_inventory_issues_entity_id", "inventory_issues", ["entity_id"])

    # 7. Minimal finance link table (references existing treasury records without copying them)
    op.create_table(
        "coffee_purchase_finance_links",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("purchase_source_id", sa.BigInteger(), sa.ForeignKey("purchase_sources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("goods_receipt_id", sa.BigInteger(), sa.ForeignKey("goods_receipts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("link_kind", sa.String(24), nullable=False),
        sa.Column("target_id", sa.BigInteger(), nullable=False),
        sa.Column("linked_amount", sa.Numeric(20, 4), nullable=True),
        sa.Column("match_mode", sa.String(20), nullable=False, server_default="manual"),
        sa.Column("match_basis", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("released_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("release_reason", sa.Text(), nullable=False, server_default=""),
        sa.CheckConstraint("link_kind IN ('personal_advance', 'operating_expense', 'invoice', 'bank_tx')", name="ck_cpfl_kind_valid"),
        sa.CheckConstraint("match_mode IN ('exact', 'candidate', 'manual')", name="ck_cpfl_mode_valid"),
        sa.CheckConstraint("status IN ('active', 'pending_confirm', 'released')", name="ck_cpfl_status_valid"),
        sa.CheckConstraint("linked_amount IS NULL OR linked_amount >= 0", name="ck_cpfl_amt_nonneg"),
    )
    op.create_index("ix_cpfl_source_id", "coffee_purchase_finance_links", ["purchase_source_id"])
    op.create_index(
        "uq_cpfl_active_target",
        "coffee_purchase_finance_links",
        ["purchase_source_id", "link_kind", "target_id"],
        unique=True,
        postgresql_where=sa.text("status != 'released'"),
    )


def downgrade() -> None:
    op.drop_index("uq_cpfl_active_target", table_name="coffee_purchase_finance_links")
    op.drop_index("ix_cpfl_source_id", table_name="coffee_purchase_finance_links")
    op.drop_table("coffee_purchase_finance_links")

    op.drop_index("ix_inventory_issues_entity_id", table_name="inventory_issues")
    op.drop_table("inventory_issues")

    op.drop_constraint("ck_inv_movements_type_valid", "inventory_movements", type_="check")
    op.create_check_constraint(
        "ck_inv_movements_type_valid",
        "inventory_movements",
        "movement_type IN ('purchase_in', 'outbound', 'packaging_use', 'stocktake_gain', 'stocktake_loss', 'transfer_in', 'transfer_out')",
    )
    op.drop_constraint("ck_inv_movements_inv_type_valid", "inventory_movements", type_="check")
    op.drop_constraint("uq_inv_movements_idempotency_key", "inventory_movements", type_="unique")
    op.drop_column("inventory_movements", "idempotency_key")
    op.drop_column("inventory_movements", "source_line_id")
    op.drop_column("inventory_movements", "inventory_type")

    op.drop_constraint("ck_inv_lots_type_valid", "inventory_lots", type_="check")
    op.drop_column("inventory_lots", "inventory_type")

    op.drop_constraint("ck_gr_lines_inv_type_valid", "goods_receipt_lines", type_="check")
    op.drop_column("goods_receipt_lines", "note")
    op.drop_column("goods_receipt_lines", "uom_code")
    op.drop_column("goods_receipt_lines", "inventory_type_snapshot")
    op.drop_column("goods_receipt_lines", "product_name_snapshot")
    op.drop_column("goods_receipt_lines", "sku_snapshot")
    op.alter_column("goods_receipt_lines", "po_line_id", existing_type=sa.BigInteger(), nullable=False)

    op.drop_constraint("ck_goods_receipts_status_valid", "goods_receipts", type_="check")
    op.drop_index("ix_goods_receipts_erp_receipt_no", table_name="goods_receipts")
    op.drop_index("ix_goods_receipts_purchase_source_id", table_name="goods_receipts")
    op.drop_column("goods_receipts", "updated_at")
    op.drop_column("goods_receipts", "reverse_reason")
    op.drop_column("goods_receipts", "reversed_at")
    op.drop_column("goods_receipts", "reversed_by")
    op.drop_column("goods_receipts", "confirmed_at")
    op.drop_column("goods_receipts", "confirmed_by")
    op.drop_column("goods_receipts", "evidence_file_ids")
    op.drop_column("goods_receipts", "erp_receipt_no")
    op.drop_column("goods_receipts", "purchase_source_id")
    op.alter_column("goods_receipts", "po_id", existing_type=sa.BigInteger(), nullable=False)

    op.drop_index("ix_purchase_sources_order_no", table_name="purchase_sources")
    op.drop_index("ix_purchase_sources_entity_id", table_name="purchase_sources")
    op.drop_table("purchase_sources")

    op.drop_constraint("ck_items_type_valid", "items", type_="check")
    op.create_check_constraint(
        "ck_items_type_valid",
        "items",
        "item_type IN ('finished', 'consumable')",
    )
