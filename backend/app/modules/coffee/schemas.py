from __future__ import annotations

from uuid import UUID

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.precision import parse_decimal


class StrictDecimalModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Warehouses, Items, External Mappings & Packaging BOMs
# ---------------------------------------------------------------------------

class WarehouseCreateRequest(StrictDecimalModel):
    entity_id: int
    code: str = Field(min_length=1, max_length=48)
    name: str = Field(min_length=1, max_length=128)
    warehouse_type: Literal["owned", "factory", "consignment", "b2c"] = "owned"
    is_sellable: bool = True
    note: str = Field(default="", max_length=4000)


class WarehouseUpdateRequest(StrictDecimalModel):
    name: str = Field(min_length=1, max_length=128)
    warehouse_type: Literal["owned", "factory", "consignment", "b2c"]
    is_sellable: bool
    is_active: bool
    note: str = Field(default="", max_length=4000)


class WarehouseOut(StrictDecimalModel):
    id: int
    entity_id: int
    code: str
    name: str
    warehouse_type: str
    is_sellable: bool
    is_active: bool
    note: str
    created_at: datetime
    archive_file_ids: list[int] = Field(default_factory=list)


class ItemCreateRequest(StrictDecimalModel):
    logical_warehouse_id: int | None = None
    entity_id: int
    sku_code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    item_type: Literal["finished", "consumable"]
    category: str = Field(default="", max_length=64)
    uom_code: str = Field(default="PCS", min_length=1, max_length=16)
    barcode: str = Field(default="", max_length=64)
    packaging_mode: Literal["bom", "none"] = "bom"
    latest_purchase_unit_cost: Decimal | str = Decimal("0")
    safety_stock_qty: Decimal | str = Decimal("0")
    note: str = Field(default="", max_length=500)

    @field_validator("latest_purchase_unit_cost", "safety_stock_qty", mode="before")
    @classmethod
    def _v_dec(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="item_decimal")


class ItemWarehouseSelection(StrictDecimalModel):
    id: int
    updated_at: datetime


class BulkItemWarehouseRequest(StrictDecimalModel):
    entity_id: int
    warehouse_id: int
    items: list[ItemWarehouseSelection] = Field(min_length=1, max_length=1000)


class ItemEditRequest(StrictDecimalModel):
    logical_warehouse_id: int | None = None
    entity_id: int
    updated_at: datetime
    name: str = Field(min_length=1, max_length=255)
    category: str = Field(max_length=64)
    barcode: str = Field(max_length=64)
    archive_fields: dict[str, str]


class ItemOut(StrictDecimalModel):
    logical_warehouse_id: int | None = None
    updated_at: datetime
    archive_fields: dict[str, str] = Field(default_factory=dict)
    id: int
    entity_id: int
    sku_code: str
    name: str
    item_type: str
    category: str
    uom_code: str
    barcode: str
    packaging_mode: str
    latest_purchase_unit_cost: str
    safety_stock_qty: str
    is_active: bool
    note: str
    created_at: datetime


class ItemExternalMappingCreateRequest(StrictDecimalModel):
    entity_id: int
    item_id: int
    external_system: str = Field(min_length=1, max_length=40)
    external_sku: str = Field(min_length=1, max_length=128)
    external_name: str = Field(default="", max_length=255)


class ItemExternalMappingOut(StrictDecimalModel):
    id: int
    entity_id: int
    item_id: int
    sku_code: str | None = None
    item_name: str | None = None
    external_system: str
    external_sku: str
    external_name: str
    created_at: datetime


class PackagingBomCreateRequest(StrictDecimalModel):
    entity_id: int
    finished_item_id: int
    consumable_item_id: int
    qty_per_unit: Decimal | str = Decimal("1")
    note: str = Field(default="", max_length=300)

    @field_validator("qty_per_unit", mode="before")
    @classmethod
    def _v_qty(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="qty_per_unit")


class PackagingBomOut(StrictDecimalModel):
    id: int
    entity_id: int
    finished_item_id: int
    finished_sku_code: str | None = None
    finished_name: str | None = None
    consumable_item_id: int
    consumable_sku_code: str | None = None
    consumable_name: str | None = None
    qty_per_unit: str
    is_active: bool
    note: str


# ---------------------------------------------------------------------------
# Purchase Orders, Cost Allocations & Goods Receipts
# ---------------------------------------------------------------------------

class PurchaseOrderLineIn(StrictDecimalModel):
    item_id: int
    qty_ordered: Decimal | str
    unit_price_excl_tax: Decimal | str
    tax_rate: Decimal | str = Decimal("0.130000")

    @field_validator("qty_ordered", "unit_price_excl_tax", "tax_rate", mode="before")
    @classmethod
    def _v_dec(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="po_line_decimal")


class PurchaseOrderCreateRequest(StrictDecimalModel):
    entity_id: int
    supplier_party_id: int
    order_date: date
    expected_date: date | None = None
    currency_code: str = Field(default="CNY", min_length=3, max_length=3)
    exchange_rate: Decimal | str = Decimal("1.00000000")
    note: str = Field(default="", max_length=500)
    lines: list[PurchaseOrderLineIn] = Field(min_length=1)

    @field_validator("exchange_rate", mode="before")
    @classmethod
    def _v_rate(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="exchange_rate")


class PurchaseOrderLineOut(StrictDecimalModel):
    id: int
    line_no: int
    item_id: int
    sku_code: str | None = None
    item_name: str | None = None
    item_type: str | None = None
    qty_ordered: str
    qty_received: str
    unit_price_excl_tax: str
    tax_rate: str
    allocated_extra_cost: str
    effective_unit_cost: str
    line_amount_excl_tax: str


class PurchaseOrderOut(StrictDecimalModel):
    id: int
    po_no: str
    entity_id: int
    supplier_party_id: int
    supplier_name: str | None = None
    order_date: date
    expected_date: date | None
    currency_code: str
    exchange_rate: str
    total_goods_amount: str
    total_extra_cost: str
    status: str
    note: str
    lines: list[PurchaseOrderLineOut] = Field(default_factory=list)
    created_at: datetime


class PurchaseCostAllocateRequest(StrictDecimalModel):
    cost_type: str = Field(default="freight", max_length=32)
    amount: Decimal | str
    allocation_method: Literal["by_amount", "by_qty"] = "by_amount"
    note: str = Field(default="", max_length=300)

    @field_validator("amount", mode="before")
    @classmethod
    def _v_amt(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="amount")


class GoodsReceiptLineIn(StrictDecimalModel):
    po_line_id: int
    qty_received: Decimal | str

    @field_validator("qty_received", mode="before")
    @classmethod
    def _v_qty(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="qty_received")


class GoodsReceiptCreateRequest(StrictDecimalModel):
    entity_id: int
    po_id: int
    warehouse_id: int
    receipt_date: date
    evidence_file_id: int | None = None
    note: str = Field(default="", max_length=500)
    lines: list[GoodsReceiptLineIn] = Field(min_length=1)
    request_id: UUID | None = None


class GoodsReceiptConfirmRequest(StrictDecimalModel):
    packaging_warehouse_id: int | None = Field(default=None, gt=0)


class GoodsReceiptLineOut(StrictDecimalModel):
    id: int
    line_no: int
    po_line_id: int
    item_id: int
    sku_code: str | None = None
    item_name: str | None = None
    qty_received: str
    unit_cost: str
    line_cost_total: str


class GoodsReceiptOut(StrictDecimalModel):
    id: int
    receipt_no: str
    entity_id: int
    po_id: int
    po_no: str | None = None
    warehouse_id: int
    warehouse_name: str | None = None
    receipt_date: date
    period_ym: str
    status: str
    subledger_item_id: int | None
    journal_entry_id: int | None
    packaging_journal_entry_id: int | None
    packaging_warehouse_id: int | None = None
    packaging_warehouse_name: str | None = None
    note: str
    lines: list[GoodsReceiptLineOut] = Field(default_factory=list)
    created_at: datetime


# ---------------------------------------------------------------------------
# FIFO Lots, Outbound (No Negative Stock by Default) & Stocktakes
# ---------------------------------------------------------------------------

class InventoryOutboundRequest(StrictDecimalModel):
    entity_id: int
    warehouse_id: int
    item_id: int
    movement_date: date
    qty: Decimal | str
    allow_negative: bool = False
    post_gl_cogs: bool = True
    note: str = Field(default="", max_length=500)

    @field_validator("qty", mode="before")
    @classmethod
    def _v_qty(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="qty")


class InventoryLotOut(StrictDecimalModel):
    id: int
    lot_no: str
    entity_id: int
    warehouse_id: int
    warehouse_name: str | None = None
    item_id: int
    sku_code: str | None = None
    item_name: str | None = None
    item_type: str | None = None
    receipt_date: date
    source_type: str
    unit_cost: str
    original_qty: str
    remaining_qty: str
    created_at: datetime


class InventoryMovementOut(StrictDecimalModel):
    id: int
    movement_no: str
    entity_id: int
    warehouse_id: int
    warehouse_name: str | None = None
    item_id: int
    sku_code: str | None = None
    item_name: str | None = None
    movement_date: date
    movement_type: str
    qty_delta: str
    unit_cost: str
    total_cost: str
    shortage_qty: str
    is_negative_stock: bool
    source_type: str | None
    source_id: str | None
    journal_entry_id: int | None
    note: str
    created_at: datetime


class StockSummaryRowOut(StrictDecimalModel):
    entity_id: int
    warehouse_id: int
    warehouse_name: str
    item_id: int
    sku_code: str
    item_name: str
    item_type: str
    uom_code: str
    on_hand_qty: str
    latest_purchase_unit_cost: str
    safety_stock_qty: str
    is_negative: bool
    below_safety: bool


class StocktakeLineIn(StrictDecimalModel):
    item_id: int
    actual_qty: Decimal | str
    reason: str = Field(default="", max_length=300)

    @field_validator("actual_qty", mode="before")
    @classmethod
    def _v_qty(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="actual_qty")


class StocktakeCreateRequest(StrictDecimalModel):
    entity_id: int
    warehouse_id: int
    stocktake_date: date
    note: str = Field(default="", max_length=500)
    lines: list[StocktakeLineIn] = Field(min_length=1)


class StocktakeLineOut(StrictDecimalModel):
    id: int
    item_id: int
    sku_code: str | None = None
    item_name: str | None = None
    book_qty: str
    actual_qty: str
    diff_qty: str
    unit_cost: str
    diff_cost: str
    reason: str


class StocktakeOut(StrictDecimalModel):
    id: int
    stocktake_no: str
    entity_id: int
    warehouse_id: int
    warehouse_name: str | None = None
    stocktake_date: date
    status: str
    journal_entry_id: int | None
    note: str
    lines: list[StocktakeLineOut] = Field(default_factory=list)
    created_at: datetime


# ---------------------------------------------------------------------------
# Stage 5: 31-Column Sales Order Ledger & FIFO Sales Dispatches
# ---------------------------------------------------------------------------

class SalesOrderLineIn(StrictDecimalModel):
    sku_code: str = Field(min_length=1, max_length=128)
    goods_name: str = Field(default="", max_length=255)
    qty: Decimal | str
    actual_outbound_qty: Decimal | str = Decimal("0")
    unit_price: Decimal | str = Decimal("0")
    line_amount: Decimal | str = Decimal("0")

    @field_validator("qty", "actual_outbound_qty", "unit_price", "line_amount", mode="before")
    @classmethod
    def _v_dec(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="sales_line_decimal")


class SalesOrderCreateRequest(StrictDecimalModel):
    entity_id: int
    order_no: str = Field(min_length=1, max_length=64)
    platform: str = Field(default="", max_length=48)
    shop_name: str = Field(default="", max_length=128)
    order_status: str = Field(default="已完成", max_length=48)
    order_date: date
    pay_date: date | None = None
    ship_date: date | None = None
    currency_code: str = Field(default="CNY", min_length=3, max_length=3)
    total_paid_amount: Decimal | str | None = None
    lines: list[SalesOrderLineIn] = Field(min_length=1)

    @field_validator("total_paid_amount", mode="before")
    @classmethod
    def _v_opt(cls, v: object) -> Decimal | None:
        if v is None or v == "":
            return None
        return parse_decimal(v, field_name="total_paid_amount")


class SalesWarehouseStockOut(StrictDecimalModel):
    warehouse_id: int
    warehouse_name: str
    sellable: bool
    purchase_in_qty: str
    outbound_qty: str
    on_hand_qty: str
    available_qty: str


class SalesOrderLineOut(StrictDecimalModel):
    id: int
    line_no: int
    sku_code: str
    goods_name: str
    item_id: int | None
    matched_sku_code: str | None = None
    qty: str
    actual_outbound_qty: str = "0"
    unit_price: str
    line_amount: str
    fifo_unit_cost: str | None = None
    fifo_cost_total: str | None = None
    packaging_cost_total: str | None = None
    gross_profit: str | None = None
    gross_margin: str | None = None
    outbound_details: list[dict] = Field(default_factory=list)
    stock_warehouse_id: int | None = None
    stock_warehouse_name: str | None = None
    available_qty: str | None = None
    sellable_total_qty: str | None = None
    warehouse_stock: list[SalesWarehouseStockOut] = Field(default_factory=list)


class SalesDispatchOut(StrictDecimalModel):
    id: int
    dispatch_no: str
    entity_id: int
    sales_order_id: int
    order_no: str | None = None
    warehouse_id: int
    warehouse_name: str | None = None
    dispatch_date: date
    total_qty: str
    total_cogs_cost: str
    has_negative_stock: bool
    journal_entry_id: int | None
    note: str
    created_at: datetime


class SalesOrderLedgerOut(StrictDecimalModel):
    source_fields: dict = Field(default_factory=dict)
    dispatch_warehouse_id: int | None = None
    id: int
    entity_id: int
    order_no: str
    platform: str
    shop_name: str
    order_status: str
    order_date: date
    pay_date: date | None
    ship_date: date | None
    currency_code: str
    total_sales_amount: str
    total_paid_amount: str
    total_qty: str = "0"
    sku_count: int = 0
    actual_outbound_qty: str = "0"
    actual_sales_date: date | None = None
    fifo_cost_total: str | None = None
    packaging_cost_total: str | None = None
    amount_difference: str | None = None
    sales_source: str = ""
    gross_profit: str | None = None
    gross_margin: str | None = None
    dispatch_status: str
    import_batch_id: int | None
    dispatch: SalesDispatchOut | None = None
    lines: list[SalesOrderLineOut] = Field(default_factory=list)
    created_at: datetime


class SalesDispatchBatchRequest(StrictDecimalModel):
    entity_id: int
    warehouse_id: int
    dispatch_date: date | None = None
    sales_order_ids: list[int] = Field(default_factory=list)
    allow_negative: bool = False
    use_order_quantity: bool = False
    dispatch_mode: Literal["order_date", "ship_time", "random"] = "order_date"
    random_seed: int | None = None
    exclude_order_ids: list[int] = Field(default_factory=list)
    target_dispatch_count: int | None = Field(default=None, ge=1, le=10000)
    max_orders: int | None = Field(default=None, ge=1, le=5000)
    after_order_date: date | None = None
    after_ship_time: str | None = None
    after_order_id: int | None = None
    note: str = Field(default="", max_length=500)


class SalesSyncResultOut(StrictDecimalModel):
    batches_scanned: int
    orders_created: int
    orders_skipped_duplicate: int
    orders_skipped_cancelled: int
    lines_created: int
    unmatched_skus: list[str] = Field(default_factory=list)


class SalesDispatchShortageSummaryOut(StrictDecimalModel):
    sku_code: str
    item_name: str
    skipped_order_count: int
    needed_qty: str
    available_qty: str
    short_qty: str
    has_date_mismatch: bool = False


class SalesDispatchBatchResultOut(StrictDecimalModel):
    dispatched_count: int
    skipped_count: int
    skipped_insufficient_count: int = 0
    skipped_order_ids: list[int] = Field(default_factory=list)
    shortage_summary: list[SalesDispatchShortageSummaryOut] = Field(default_factory=list)
    dispatch_mode: str = "order_date"
    random_seed_used: int | None = None
    total_cogs_cost: str
    negative_stock_orders: int
    # Orders dispatched without a cost entry because every outbound line cost 0.
    cost_incomplete_orders: int = 0
    # Orders dispatched in already-closed accounting periods where stock was deducted but GL posting was skipped.
    gl_skipped_closed_orders: int = 0
    remaining_pending_count: int = 0
    next_cursor_date: date | None = None
    next_cursor_ship_time: str | None = None
    next_cursor_id: int | None = None
    dispatches: list[SalesDispatchOut] = Field(default_factory=list)


class SalesDispatchReverseRequest(StrictDecimalModel):
    reason: str = Field(min_length=1, max_length=500)


class SalesDispatchReverseResultOut(StrictDecimalModel):
    sales_order_id: int
    order_no: str
    reversed_dispatch_no: str
    restored_qty: str
    reversed_cogs_cost: str
    reversed_journal_entry_id: int | None = None
    dispatch_status: str = "pending"


# ---------------------------------------------------------------------------
# Direct Purchase Sources, Goods Receipts, Simple Inventory Issues & Finance Recon
# ---------------------------------------------------------------------------

class PurchaseSourceIn(StrictDecimalModel):
    platform_code: str = Field(min_length=1, max_length=32)
    platform_order_no: str = Field(min_length=1, max_length=128)
    order_date: date | None = None
    paid_at: date | None = None
    payer_party_id: int | None = None
    supplier_name: str = Field(default="", max_length=200)
    paid_amount: Decimal | str | None = None
    currency_code: str = Field(default="CNY", min_length=3, max_length=3)
    evidence_file_ids: list[int] = Field(default_factory=list)
    note: str = Field(default="", max_length=500)

    @field_validator("paid_amount", mode="before")
    @classmethod
    def _v_paid_amt(cls, v: object) -> Decimal | None:
        if v is None or v == "":
            return None
        return parse_decimal(v, field_name="paid_amount")


class PurchaseSourceOut(StrictDecimalModel):
    id: int
    entity_id: int
    platform_code: str
    platform_label: str = ""
    platform_order_no: str
    order_date: date | None
    paid_at: date | None
    payer_party_id: int | None
    payer_name: str | None = None
    supplier_name: str
    paid_amount: str | None
    currency_code: str
    evidence_file_ids: list[int] = Field(default_factory=list)
    note: str
    receipt_count: int = 0
    created_at: datetime


class DirectGoodsReceiptLineIn(StrictDecimalModel):
    item_id: int
    inventory_type: Literal["finished", "consumable"] | None = None
    qty_received: Decimal | str
    unit_cost: Decimal | str = Decimal("0")
    note: str = Field(default="", max_length=300)

    @field_validator("qty_received", "unit_cost", mode="before")
    @classmethod
    def _v_line_dec(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="receipt_line_decimal")


class DirectGoodsReceiptCreateRequest(StrictDecimalModel):
    entity_id: int
    warehouse_id: int
    receipt_date: date
    erp_receipt_no: str | None = Field(default=None, max_length=64)
    source: PurchaseSourceIn
    evidence_file_ids: list[int] = Field(default_factory=list)
    note: str = Field(default="", max_length=500)
    lines: list[DirectGoodsReceiptLineIn] = Field(min_length=1)


class DirectGoodsReceiptUpdateRequest(StrictDecimalModel):
    order_date: date | None = None
    warehouse_id: int | None = None
    receipt_date: date | None = None
    erp_receipt_no: str | None = Field(default=None, max_length=64)
    source: PurchaseSourceIn | None = None
    evidence_file_ids: list[int] | None = None
    note: str | None = Field(default=None, max_length=500)
    lines: list[DirectGoodsReceiptLineIn] | None = None


class DirectGoodsReceiptSplitLine(StrictDecimalModel):
    line_id: int
    qty: Decimal | str
    expected_qty: Decimal | str

    @field_validator("qty", "expected_qty", mode="before")
    @classmethod
    def _parse_qty(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="split_qty")


class DirectGoodsReceiptSplitRequest(StrictDecimalModel):
    lines: list[DirectGoodsReceiptSplitLine] = Field(min_length=1)


class DirectGoodsReceiptReverseRequest(StrictDecimalModel):
    reason: str = Field(min_length=1, max_length=500)


class DirectGoodsReceiptReturnBatchRequest(DirectGoodsReceiptReverseRequest):
    receipt_ids: list[int] = Field(min_length=1, max_length=100)


class DirectGoodsReceiptLineOut(StrictDecimalModel):
    id: int
    line_no: int
    item_id: int
    sku_code: str
    item_name: str
    inventory_type: str
    uom_code: str
    qty_received: str
    unit_cost: str
    line_cost_total: str
    note: str


class PurchaseCostLineOverride(StrictDecimalModel):
    line_id: int = Field(gt=0)
    amount: Decimal = Field(ge=0, max_digits=18, decimal_places=2)


class PurchaseCostCorrectionRequest(StrictDecimalModel):
    expected_purchase_amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    expected_invoice_amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    line_overrides: list[PurchaseCostLineOverride] | None = None


class FinanceCheckSummaryOut(StrictDecimalModel):
    personal_advance_status: str
    expense_status: str
    invoice_status: str
    purchase_cost_amount: str | None = None
    invoice_amount: str | None = None
    payment_status: str
    personal_payment_status: str = "unknown"
    overall_status: str
    pending_confirm_count: int = 0
    matched_count: int = 0
    red_offset_exceeded: bool = False
    red_offset_over_amount: str | None = None
    payment_diagnosis: str = "unpaid_or_pending"
    payment_diagnosis_note: str | None = None


class DirectGoodsReceiptOut(StrictDecimalModel):
    id: int
    receipt_no: str
    erp_receipt_no: str | None
    entity_id: int
    purchase_source_id: int | None
    platform_code: str = ""
    platform_label: str = ""
    platform_order_no: str = ""
    supplier_name: str = ""
    order_date: date | None = None
    warehouse_id: int
    warehouse_name: str = ""
    receipt_date: date
    status: str
    total_qty: str
    item_summary: str
    inventory_types: list[str] = Field(default_factory=list)
    evidence_file_ids: list[int] = Field(default_factory=list)
    note: str
    confirmed_by: int | None = None
    confirmed_at: datetime | None = None
    reversed_by: int | None = None
    reversed_at: datetime | None = None
    reverse_reason: str = ""
    finance_summary: FinanceCheckSummaryOut | None = None
    lines: list[DirectGoodsReceiptLineOut] = Field(default_factory=list)
    created_at: datetime


class DirectGoodsReceiptListOut(StrictDecimalModel):
    items: list[DirectGoodsReceiptOut]
    total: int
    draft_count: int
    posted_count: int
    incomplete_finance_count: int
    missing_invoice_count: int = 0
    missing_personal_payment_count: int = 0
    unknown_personal_payment_count: int = 0
    page: int
    page_size: int


class InventoryBalanceRowOut(StrictDecimalModel):
    entity_id: int
    warehouse_id: int
    warehouse_name: str
    item_id: int
    sku_code: str
    item_name: str
    inventory_type: str
    uom_code: str
    in_qty: str
    out_qty: str
    on_hand_qty: str
    safety_stock_qty: str
    below_safety: bool


class InventoryIssueCreateRequest(StrictDecimalModel):
    entity_id: int
    warehouse_id: int
    item_id: int
    inventory_type: Literal["finished", "consumable"] | None = None
    qty: Decimal | str
    issue_date: date
    reason_type: Literal["sale", "internal_use", "damage", "other"] = "other"
    evidence_file_ids: list[int] = Field(default_factory=list)
    note: str = Field(default="", max_length=500)

    @field_validator("qty", mode="before")
    @classmethod
    def _v_issue_qty(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="qty")


class InventoryIssueOut(StrictDecimalModel):
    id: int
    issue_no: str
    entity_id: int
    warehouse_id: int
    warehouse_name: str = ""
    item_id: int
    sku_code: str = ""
    item_name: str = ""
    inventory_type: str
    uom_code: str = "PCS"
    qty: str
    issue_date: date
    reason_type: str
    status: str
    evidence_file_ids: list[int] = Field(default_factory=list)
    note: str
    movement_id: int | None = None
    total_cost: str | None = None
    confirmed_at: datetime | None = None
    created_at: datetime


class DirectReceiptPackagingRequirementOut(StrictDecimalModel):
    consumable_item_id: int
    sku_code: str
    item_name: str
    warehouse_id: int | None = None
    warehouse_name: str = ""
    uom_code: str = "PCS"
    required_qty: str
    available_on_date: str
    total_on_hand: str
    shortage_qty: str
    date_mismatch: bool = False
    warehouse_unassigned: bool = False
    finished_skus: list[str] = Field(default_factory=list)


class DirectReceiptPackagingOut(StrictDecimalModel):
    receipt_id: int
    receipt_no: str
    receipt_date: date
    status: str
    ready_to_confirm: bool
    total_packaging_cost: str = "0.00"
    requirements: list[DirectReceiptPackagingRequirementOut] = Field(default_factory=list)
    linked_issues: list[InventoryIssueOut] = Field(default_factory=list)


class FinanceLinkRecordOut(StrictDecimalModel):
    id: int
    link_kind: str
    target_id: int
    doc_no: str
    doc_date: str | None = None
    party_name: str = ""
    amount: str = "0.00"
    linked_amount: str | None = None
    live_status: str
    live_status_label: str
    match_mode: str
    match_basis: str
    status: str
    extra_info: dict[str, object] = Field(default_factory=dict)
    created_at: datetime


class FinanceReconciliationDetailOut(StrictDecimalModel):
    purchase_source_id: int
    summary: FinanceCheckSummaryOut
    links: list[FinanceLinkRecordOut] = Field(default_factory=list)


class FinanceCandidateOut(StrictDecimalModel):
    link_kind: str
    target_id: int
    doc_no: str
    doc_date: str | None = None
    party_name: str = ""
    amount: str = "0.00"
    live_status: str
    live_status_label: str
    memo: str = ""


class FinanceLinkCreateRequest(StrictDecimalModel):
    restore_ignored: bool = False
    reference_reason: str | None = Field(default=None, max_length=350)
    link_kind: Literal["personal_advance", "operating_expense", "invoice", "bank_tx"]
    target_id: int = Field(gt=0)
    goods_receipt_id: int | None = None
    linked_amount: Decimal | str | None = None
    match_basis: str = Field(default="人工核对关联", min_length=1, max_length=500)

    @field_validator("linked_amount", mode="before")
    @classmethod
    def _v_link_amt(cls, v: object) -> Decimal | None:
        if v is None or v == "":
            return None
        return parse_decimal(v, field_name="linked_amount")


class FinanceLinkReleaseRequest(StrictDecimalModel):
    reason: str = Field(min_length=1, max_length=500)


class ReceiptQuantityCorrection(StrictDecimalModel):
    receipt_id: int = Field(gt=0)
    line_id: int = Field(gt=0)
    expected_qty: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
    expected_amount: Decimal = Field(ge=0, max_digits=20, decimal_places=2)
    qty: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
