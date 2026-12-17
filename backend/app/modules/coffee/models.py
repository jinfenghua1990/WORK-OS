from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base


class B2BQuotation(Base):
    __tablename__ = "coffee_b2b_quotations"
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False, index=True)
    customer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("parties.id"), nullable=False)
    quote_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    quote_date: Mapped[date] = mapped_column(Date, nullable=False)
    valid_days: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")
    sales_order_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("sales_order_ledger.id"), unique=True)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

class Warehouse(Base):
    __tablename__ = "warehouses"
    __table_args__ = (
        UniqueConstraint("entity_id", "code", name="uq_warehouses_entity_code"),
        CheckConstraint("warehouse_type IN ('owned', 'factory', 'consignment', 'b2c')", name="ck_warehouses_type_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(48), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    warehouse_type: Mapped[str] = mapped_column(String(24), default="owned", nullable=False)
    is_sellable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Item(Base):
    logical_warehouse_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("warehouses.id"))
    archive_fields: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict, nullable=False)
    __tablename__ = "items"
    __table_args__ = (
        UniqueConstraint("entity_id", "sku_code", name="uq_items_entity_sku"),
        CheckConstraint("item_type IN ('finished', 'gift', 'consumable')", name="ck_items_type_valid"),
        CheckConstraint("packaging_mode IN ('bom', 'none')", name="ck_items_pkg_mode_valid"),
        CheckConstraint("latest_purchase_unit_cost >= 0", name="ck_items_cost_nonneg"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    sku_code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    item_type: Mapped[str] = mapped_column(String(20), nullable=False)
    category: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    uom_code: Mapped[str] = mapped_column(String(16), ForeignKey("uoms.code"), default="PCS", nullable=False)
    barcode: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    packaging_mode: Mapped[str] = mapped_column(String(16), default="bom", nullable=False)
    latest_purchase_unit_cost: Mapped[Decimal] = mapped_column(Numeric(20, 6), default=Decimal("0"), nullable=False)
    safety_stock_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ItemExternalMapping(Base):
    __tablename__ = "item_external_mappings"
    __table_args__ = (UniqueConstraint("entity_id", "external_system", "external_sku", name="uq_item_ext_map_sku"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="CASCADE"), nullable=False)
    external_system: Mapped[str] = mapped_column(String(40), nullable=False)
    external_sku: Mapped[str] = mapped_column(String(128), nullable=False)
    external_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PackagingBom(Base):
    __tablename__ = "packaging_boms"
    __table_args__ = (
        UniqueConstraint("finished_item_id", "consumable_item_id", name="uq_packaging_bom_pair"),
        CheckConstraint("qty_per_unit > 0", name="ck_packaging_bom_qty_pos"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    finished_item_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("items.id", ondelete="CASCADE"), nullable=False
    )
    consumable_item_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("items.id", ondelete="CASCADE"), nullable=False
    )
    qty_per_unit: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("1"), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'confirmed', 'partial_received', 'received', 'cancelled')",
            name="ck_po_status_valid",
        ),
        CheckConstraint("exchange_rate > 0", name="ck_po_rate_pos"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    po_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    supplier_party_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("parties.id"), nullable=False)
    order_date: Mapped[date] = mapped_column(Date, nullable=False)
    expected_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    currency_code: Mapped[str] = mapped_column(String(3), ForeignKey("currencies.code"), default="CNY", nullable=False)
    exchange_rate: Mapped[Decimal] = mapped_column(Numeric(20, 8), default=Decimal("1"), nullable=False)
    total_goods_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    total_extra_cost: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="confirmed", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class PurchaseOrderLine(Base):
    __tablename__ = "purchase_order_lines"
    __table_args__ = (UniqueConstraint("po_id", "line_no", name="uq_po_lines_no"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    po_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id"), nullable=False)
    qty_ordered: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    qty_received: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"), nullable=False)
    unit_price_excl_tax: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(10, 6), default=Decimal("0.130000"), nullable=False)
    allocated_extra_cost: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    effective_unit_cost: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    line_amount_excl_tax: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)


class PurchaseCostAllocation(Base):
    __tablename__ = "purchase_cost_allocations"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_po_cost_alloc_amt_pos"),
        CheckConstraint("allocation_method IN ('by_amount', 'by_qty')", name="ck_po_cost_alloc_method"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    po_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    cost_type: Mapped[str] = mapped_column(String(32), default="freight", nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    allocation_method: Mapped[str] = mapped_column(String(20), default="by_amount", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PurchaseSource(Base):
    __tablename__ = "purchase_sources"
    __table_args__ = (
        UniqueConstraint("entity_id", "platform_code", "platform_order_no", name="uq_purchase_sources_entity_plat_no"),
        CheckConstraint("paid_amount IS NULL OR paid_amount >= 0", name="ck_purchase_sources_paid_nonneg"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False, index=True)
    platform_code: Mapped[str] = mapped_column(String(32), nullable=False)
    platform_order_no: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    order_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    paid_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    payer_party_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("parties.id"), nullable=True)
    supplier_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    paid_amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 4), nullable=True)
    currency_code: Mapped[str] = mapped_column(String(3), ForeignKey("currencies.code"), default="CNY", nullable=False)
    evidence_file_ids: Mapped[list[int]] = mapped_column(JSONB, default=list, nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class GoodsReceipt(Base):
    __tablename__ = "goods_receipts"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'posted', 'reversed')", name="ck_goods_receipts_status_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    receipt_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    erp_receipt_no: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    po_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_orders.id"), nullable=True)
    purchase_source_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("purchase_sources.id"), nullable=True, index=True
    )
    warehouse_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("warehouses.id"), nullable=False)
    receipt_date: Mapped[date] = mapped_column(Date, nullable=False)
    period_ym: Mapped[str] = mapped_column(String(7), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    subledger_item_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("subledger_items.id"), nullable=True)
    journal_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("journal_entries.id"), nullable=True)
    packaging_journal_entry_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("journal_entries.id"), nullable=True
    )
    evidence_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("evidence_files.id"), nullable=True)
    evidence_file_ids: Mapped[list[int]] = mapped_column(JSONB, default=list, nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reversed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reverse_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class GoodsReceiptLine(Base):
    __tablename__ = "goods_receipt_lines"
    __table_args__ = (
        UniqueConstraint("receipt_id", "line_no", name="uq_gr_lines_no"),
        CheckConstraint("qty_received > 0", name="ck_gr_lines_qty_pos"),
        CheckConstraint("inventory_type_snapshot IN ('finished', 'gift', 'consumable')", name="ck_gr_lines_inv_type_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    receipt_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("goods_receipts.id", ondelete="CASCADE"), nullable=False
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    po_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id"), nullable=True)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id"), nullable=False)
    sku_snapshot: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    product_name_snapshot: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    inventory_type_snapshot: Mapped[str] = mapped_column(String(20), default="finished", nullable=False)
    uom_code: Mapped[str] = mapped_column(String(16), default="PCS", nullable=False)
    qty_received: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(20, 6), default=Decimal("0"), nullable=False)
    line_cost_total: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)


class InventoryLot(Base):
    __tablename__ = "inventory_lots"
    __table_args__ = (
        CheckConstraint("original_qty > 0", name="ck_inv_lots_orig_pos"),
        CheckConstraint("remaining_qty >= 0 AND remaining_qty <= original_qty", name="ck_inv_lots_rem_range"),
        CheckConstraint("unit_cost >= 0", name="ck_inv_lots_cost_nonneg"),
        CheckConstraint("inventory_type IN ('finished', 'gift', 'consumable')", name="ck_inv_lots_type_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    lot_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("warehouses.id"), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id"), nullable=False)
    inventory_type: Mapped[str] = mapped_column(String(20), default="finished", nullable=False)
    receipt_date: Mapped[date] = mapped_column(Date, nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), default="goods_receipt", nullable=False)
    source_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    original_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    remaining_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class InventoryMovement(Base):
    __tablename__ = "inventory_movements"
    __table_args__ = (
        CheckConstraint(
            "movement_type IN ('purchase_in', 'outbound', 'packaging_use', 'stocktake_gain', 'stocktake_loss', 'transfer_in', 'transfer_out', 'adjustment', 'reversal')",
            name="ck_inv_movements_type_valid",
        ),
        CheckConstraint("inventory_type IN ('finished', 'gift', 'consumable')", name="ck_inv_movements_inv_type_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    movement_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("warehouses.id"), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id"), nullable=False)
    inventory_type: Mapped[str] = mapped_column(String(20), default="finished", nullable=False)
    movement_date: Mapped[date] = mapped_column(Date, nullable=False)
    movement_type: Mapped[str] = mapped_column(String(32), nullable=False)
    qty_delta: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(20, 6), default=Decimal("0"), nullable=False)
    total_cost: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    shortage_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"), nullable=False)
    is_negative_stock: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_line_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    journal_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("journal_entries.id"), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class InventoryIssue(Base):
    __tablename__ = "inventory_issues"
    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_inv_issues_qty_pos"),
        CheckConstraint("inventory_type IN ('finished', 'gift', 'consumable')", name="ck_inv_issues_type_valid"),
        CheckConstraint("reason_type IN ('sale', 'gift', 'internal_use', 'damage', 'other')", name="ck_inv_issues_reason_valid"),
        CheckConstraint("status IN ('draft', 'confirmed')", name="ck_inv_issues_status_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    issue_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False, index=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("warehouses.id"), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id"), nullable=False)
    inventory_type: Mapped[str] = mapped_column(String(20), nullable=False)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    issue_date: Mapped[date] = mapped_column(Date, nullable=False)
    reason_type: Mapped[str] = mapped_column(String(24), default="other", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    evidence_file_ids: Mapped[list[int]] = mapped_column(JSONB, default=list, nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    movement_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("inventory_movements.id"), nullable=True)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class CoffeePurchaseFinanceLink(Base):
    __tablename__ = "coffee_purchase_finance_links"
    __table_args__ = (
        CheckConstraint(
            "link_kind IN ('personal_advance', 'operating_expense', 'invoice', 'bank_tx')",
            name="ck_cpfl_kind_valid",
        ),
        CheckConstraint("match_mode IN ('exact', 'candidate', 'manual')", name="ck_cpfl_mode_valid"),
        CheckConstraint("status IN ('active', 'pending_confirm', 'released')", name="ck_cpfl_status_valid"),
        CheckConstraint("linked_amount IS NULL OR linked_amount >= 0", name="ck_cpfl_amt_nonneg"),
        Index(
            "uq_cpfl_active_target",
            "purchase_source_id",
            "link_kind",
            "target_id",
            unique=True,
            postgresql_where=text("status != 'released'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    purchase_source_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("purchase_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    goods_receipt_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("goods_receipts.id", ondelete="SET NULL"), nullable=True
    )
    link_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    target_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    linked_amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 4), nullable=True)
    match_mode: Mapped[str] = mapped_column(String(20), default="manual", nullable=False)
    match_basis: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    released_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    release_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)


class FifoConsumption(Base):
    __tablename__ = "fifo_consumptions"
    __table_args__ = (CheckConstraint("qty_consumed > 0", name="ck_fifo_cons_qty_pos"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    movement_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("inventory_movements.id", ondelete="CASCADE"), nullable=False
    )
    lot_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventory_lots.id"), nullable=False)
    qty_consumed: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    cost_total: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Stocktake(Base):
    __tablename__ = "stocktakes"
    __table_args__ = (CheckConstraint("status IN ('draft', 'confirmed')", name="ck_stocktakes_status_valid"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    stocktake_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("warehouses.id"), nullable=False)
    stocktake_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    journal_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("journal_entries.id"), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class StocktakeLine(Base):
    __tablename__ = "stocktake_lines"
    __table_args__ = (UniqueConstraint("stocktake_id", "item_id", name="uq_stocktake_line_item"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    stocktake_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stocktakes.id", ondelete="CASCADE"), nullable=False
    )
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id"), nullable=False)
    book_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    actual_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    diff_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(20, 6), default=Decimal("0"), nullable=False)
    diff_cost: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)


class SalesOrderLedger(Base):
    """31-column Sales Order Ledger (order facts & outbound qty only; external cost ignored)."""

    __tablename__ = "sales_order_ledger"
    __table_args__ = (
        UniqueConstraint("entity_id", "order_no", name="uq_sales_ledger_entity_order_no"),
        UniqueConstraint("entity_id", "source_system", "source_key", name="uq_sales_ledger_source_key"),
        CheckConstraint(
            "dispatch_status IN ('pending', 'dispatched', 'skipped_cancelled', 'error')",
            name="ck_sales_ledger_dispatch_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    order_no: Mapped[str] = mapped_column(String(64), nullable=False)
    platform: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    shop_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    order_status: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    order_date: Mapped[date] = mapped_column(Date, nullable=False)
    pay_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    ship_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    currency_code: Mapped[str] = mapped_column(String(3), ForeignKey("currencies.code"), default="CNY", nullable=False)
    total_sales_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    total_paid_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    dispatch_status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False, index=True)
    import_batch_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("import_batches.id"), nullable=True)
    source_system: Mapped[str] = mapped_column(String(40), default="sales_ledger_31", nullable=False)
    source_key: Mapped[str] = mapped_column(String(128), nullable=False)
    raw_31_json: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class SalesOrderLedgerLine(Base):
    __tablename__ = "sales_order_ledger_lines"
    __table_args__ = (
        UniqueConstraint("sales_order_id", "line_no", name="uq_sales_ledger_lines_no"),
        CheckConstraint("qty > 0", name="ck_sales_ledger_lines_qty_pos"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    sales_order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sales_order_ledger.id", ondelete="CASCADE"), nullable=False, index=True
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    sku_code: Mapped[str] = mapped_column(String(128), nullable=False)
    goods_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    item_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("items.id"), nullable=True)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    actual_outbound_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(20, 6), default=Decimal("0"), nullable=False)
    line_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)


class SalesDispatch(Base):
    __tablename__ = "sales_dispatches"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    dispatch_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    sales_order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sales_order_ledger.id"), nullable=False, unique=True
    )
    warehouse_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("warehouses.id"), nullable=False)
    dispatch_date: Mapped[date] = mapped_column(Date, nullable=False)
    total_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"), nullable=False)
    total_cogs_cost: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    has_negative_stock: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    journal_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("journal_entries.id"), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
