from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.precision import parse_decimal


class StrictDecimalModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Bank Accounts, Statements & Transactions
# ---------------------------------------------------------------------------

class BankAccountCreateRequest(StrictDecimalModel):
    entity_id: int
    account_code: str = Field(min_length=1, max_length=48)
    account_name: str = Field(min_length=1, max_length=128)
    bank_name: str = Field(default="", max_length=128)
    account_number_mask: str = Field(default="", max_length=64)
    currency_code: str = Field(default="CNY", min_length=3, max_length=3)
    gl_account_id: int | None = None


class BankAccountOut(StrictDecimalModel):
    id: int
    entity_id: int
    account_code: str
    account_name: str
    bank_name: str
    account_number_mask: str
    currency_code: str
    gl_account_id: int
    gl_account_code: str | None = None
    is_active: bool
    created_at: datetime


class BankStatementCreateRequest(StrictDecimalModel):
    entity_id: int
    bank_account_id: int
    period_ym: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    opening_balance: Decimal | str
    closing_balance: Decimal | str
    evidence_file_id: int | None = None
    note: str = Field(default="", max_length=500)

    @field_validator("opening_balance", "closing_balance", mode="before")
    @classmethod
    def _v_dec(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="balance")


class BankStatementOut(StrictDecimalModel):
    id: int
    entity_id: int
    bank_account_id: int
    bank_account_name: str | None = None
    period_ym: str
    currency_code: str
    opening_balance: str
    closing_balance: str
    evidence_file_id: int | None
    status: str
    note: str
    created_at: datetime


class BankTxDimensionsUpdateRequest(StrictDecimalModel):
    business_line_id: int | None = None
    project_id: int | None = None
    party_id: int | None = None
    processing_memo: str = Field(default="", max_length=500)


class BankTxAllocationIn(StrictDecimalModel):
    """One accounting line of a direct-account claim.

    ``account_id`` must reference an active leaf account of the current entity's chart of accounts.
    Auxiliary dimensions are validated against the account's ``requires_*`` flags in the service layer.
    """

    account_id: int
    amount: Decimal | str
    business_line_id: int | None = None
    project_id: int | None = None
    party_id: int | None = None
    memo: str = Field(default="", max_length=300)

    @field_validator("amount", mode="before")
    @classmethod
    def _v_amount(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="amount")


class BankTxClaimRequest(StrictDecimalModel):
    accounting_mode: Literal["subledger", "direct", "internal_transfer", "suspense"] | None = None
    # Legacy field kept for backward compatibility with older clients; mapped onto accounting_mode.
    claim_mode: Literal["subledger", "suspense"] | None = None
    subledger_item_id: int | None = None
    counter_bank_account_id: int | None = None
    allocations: list[BankTxAllocationIn] = Field(default_factory=list)
    settlement_rate: Decimal | str = Decimal("1.00000000")
    business_line_id: int | None = None
    project_id: int | None = None
    party_id: int | None = None
    note: str = Field(default="", max_length=500)
    auto_approve: bool = False

    @field_validator("settlement_rate", mode="before")
    @classmethod
    def _v_rate(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="settlement_rate")

    @property
    def resolved_mode(self) -> str:
        if self.accounting_mode:
            return self.accounting_mode
        return self.claim_mode or "suspense"


class BankTxReclassifyRequest(StrictDecimalModel):
    """Reclassify a transaction previously parked in the suspense account into real accounts."""

    allocations: list[BankTxAllocationIn] = Field(min_length=1)
    note: str = Field(default="", max_length=500)
    auto_approve: bool = False


class BankTxAllocationOut(BaseModel):
    id: int
    line_no: int
    account_id: int
    account_code: str | None = None
    account_name: str | None = None
    account_category: str | None = None
    amount: str
    business_line_id: int | None = None
    project_id: int | None = None
    party_id: int | None = None
    party_name: str | None = None
    memo: str = ""
    journal_entry_id: int | None = None


class BankTxDirectionTotalOut(BaseModel):
    direction: str
    currency_code: str
    total_amount: str


class BankTxPeriodCountOut(BaseModel):
    period_ym: str
    count: int


class BankTxSummaryOut(BaseModel):
    """Aggregates for the bank-claim workbench, scoped by the same filters as the list."""

    total: int
    by_status: dict[str, int] = Field(default_factory=dict)
    by_direction: list[BankTxDirectionTotalOut] = Field(default_factory=list)
    periods: list[BankTxPeriodCountOut] = Field(default_factory=list)
    earliest_date: date | None = None
    latest_date: date | None = None


class BankTransactionOut(StrictDecimalModel):
    booked_subjects: dict[str,str] = Field(default_factory=dict)
    accounting_account_id: int | None = None
    id: int
    entity_id: int
    bank_account_id: int
    bank_account_code: str | None = None
    bank_account_name: str | None = None
    import_batch_id: int | None
    evidence_file_id: int | None
    original_headers: list[str] | None = None
    original_cells: list[str] | None = None
    source_batch_code: str | None = None
    source_file_name: str | None = None
    tx_date: date
    period_ym: str
    direction: str
    amount: str
    currency_code: str
    raw_summary: str
    counterparty_raw: str
    raw_account_ref: str
    source_system: str
    source_key: str
    claim_status: str
    archived: bool = False
    accounting_mode: str | None = None
    counter_bank_account_id: int | None = None
    counter_bank_account_code: str | None = None
    counter_bank_account_name: str | None = None
    business_line_id: int | None
    project_id: int | None
    party_id: int | None
    party_name: str | None = None
    claimed_subledger_item_id: int | None
    subledger_settlement_id: int | None
    journal_entry_id: int | None
    allocations: list[BankTxAllocationOut] = Field(default_factory=list)
    processing_memo: str
    claimed_by: int | None
    claimed_at: datetime | None
    created_at: datetime


# ---------------------------------------------------------------------------
# Invoices (Input / Output strictly isolated)
# ---------------------------------------------------------------------------

class InvoiceLineIn(StrictDecimalModel):
    item_name: str = Field(default="默认应税明细", max_length=255)
    spec: str | None = Field(default=None, max_length=120)
    unit: str | None = Field(default=None, max_length=30)
    quantity: Decimal | str | None = None
    unit_price: Decimal | str | None = None
    tax_rate: Decimal | str = Decimal("0.130000")
    tax_treatment: Literal["taxable", "zero_rate", "exempt", "non_taxable"] | None = None
    amount_excl_tax: Decimal | str
    tax_amount: Decimal | str

    @field_validator("quantity", "unit_price", mode="before")
    @classmethod
    def _v_opt_dec(cls, v: object) -> Decimal | None:
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        return parse_decimal(v, field_name="invoice_line_optional_decimal")

    @field_validator("tax_rate", "amount_excl_tax", "tax_amount", mode="before")
    @classmethod
    def _v_dec(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="invoice_line_decimal")


class InvoiceLineOut(StrictDecimalModel):
    id: int
    line_no: int
    item_name: str
    tax_rate: str
    tax_treatment: str | None = None
    amount_excl_tax: str
    tax_amount: str
    total_amount: str


class InvoiceCreateRequest(StrictDecimalModel):
    entity_id: int
    invoice_no: str = Field(min_length=1, max_length=64)
    invoice_code: str = Field(default="", max_length=64)
    invoice_type: str = Field(default="数电普通发票", max_length=64)
    is_red: bool = False
    original_invoice_id: int | None = None
    issue_date: date
    party_id: int | None = None
    counterparty_name: str = Field(default="", max_length=255)
    currency_code: str = Field(default="CNY", min_length=3, max_length=3)
    exchange_rate: Decimal | str = Decimal("1.00000000")
    business_line_id: int | None = None
    project_id: int | None = None
    source_order_refs: list[str] = Field(default_factory=list)
    remark: str = Field(default="", max_length=1000)
    evidence_file_id: int | None = None
    lines: list[InvoiceLineIn] = Field(min_length=1)

    @field_validator("exchange_rate", mode="before")
    @classmethod
    def _v_rate(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="exchange_rate")


class InvoiceTaxCertChangeRequest(StrictDecimalModel):
    to_status: Literal["pending", "verified_deductible", "non_deductible", "void"]
    event_date: date
    tax_period_ym: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    evidence_file_id: int | None = None
    note: str = Field(default="", max_length=500)
    auto_approve: bool = False


class InvoiceSubledgerLinkRequest(StrictDecimalModel):
    subledger_item_id: int
    linked_amount: Decimal | str
    memo: str = Field(default="", max_length=500)

    @field_validator("linked_amount", mode="before")
    @classmethod
    def _v_amt(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="linked_amount")


class InvoiceOut(StrictDecimalModel):
    id: int
    entity_id: int
    direction: str
    invoice_no: str
    invoice_code: str
    invoice_type: str
    is_red: bool
    original_invoice_id: int | None
    original_invoice_no: str | None
    issue_date: date
    period_ym: str
    party_id: int | None
    counterparty_name: str
    counterparty_tax_id: str | None = None
    currency_code: str
    exchange_rate: str
    amount_excl_tax: str
    tax_amount: str
    total_amount: str
    base_amount_excl_tax: str
    base_tax_amount: str
    base_total_amount: str
    tax_status: str
    tax_cert_period_ym: str | None
    tax_cert_note: str
    business_line_id: int | None
    project_id: int | None
    source_order_refs: list[str]
    remark: str
    import_batch_id: int | None
    evidence_file_id: int | None
    linked_subledger_total: str = "0.00"
    advance_amount: str | None = None
    bound_to_advance: bool = False
    red_offset_status: str = "none"
    red_flushed_amount: str = "0.00"
    red_offset_invoice_nos: list[str] = Field(default_factory=list)
    lines: list[InvoiceLineOut] = Field(default_factory=list)
    created_at: datetime


# ---------------------------------------------------------------------------
# Operating Expenses & Allocations
# ---------------------------------------------------------------------------

class OperatingExpenseCreateRequest(StrictDecimalModel):
    entity_id: int
    expense_date: date
    account_id: int
    counter_account_id: int | None = None
    business_line_id: int | None = None
    party_id: int | None = None
    invoice_id: int | None = None
    currency_code: str = Field(default="CNY", min_length=3, max_length=3)
    amount: Decimal | str
    description: str = Field(min_length=2, max_length=500)

    @field_validator("amount", mode="before")
    @classmethod
    def _v_amt(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="amount")


class ExpenseAllocationSplitIn(StrictDecimalModel):
    target_business_line_id: int | None = None
    target_project_id: int | None = None
    allocation_ratio: Decimal | str | None = None
    allocated_amount: Decimal | str
    memo: str = Field(default="", max_length=300)

    @field_validator("allocated_amount", mode="before")
    @classmethod
    def _v_amt(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="allocated_amount")

    @field_validator("allocation_ratio", mode="before")
    @classmethod
    def _v_ratio(cls, v: object) -> Decimal | None:
        if v is None or v == "":
            return None
        return parse_decimal(v, field_name="allocation_ratio")


class ExpenseAllocateRequest(StrictDecimalModel):
    allocation_date: date
    splits: list[ExpenseAllocationSplitIn] = Field(min_length=1)


class ExpenseRecallRequest(StrictDecimalModel):
    recall_date: date
    reason: str = Field(min_length=2, max_length=300)


class ExpenseAllocationOut(StrictDecimalModel):
    id: int
    allocation_no: str
    expense_id: int
    allocation_date: date
    period_ym: str
    target_business_line_id: int | None
    target_business_line_name: str | None = None
    target_project_id: int | None
    allocation_ratio: str
    allocated_amount: str
    status: str
    journal_entry_id: int | None
    recall_journal_entry_id: int | None
    memo: str
    created_at: datetime


class OperatingExpenseOut(StrictDecimalModel):
    id: int
    expense_no: str
    entity_id: int
    expense_date: date
    period_ym: str
    account_id: int
    account_code: str | None = None
    account_name: str | None = None
    business_line_id: int | None
    business_line_name: str | None = None
    party_id: int | None
    invoice_id: int | None
    currency_code: str
    amount: str
    allocated_amount: str
    remaining_amount: str
    allocation_status: str
    description: str
    journal_entry_id: int | None
    allocations: list[ExpenseAllocationOut] = Field(default_factory=list)
    created_at: datetime


# ---------------------------------------------------------------------------
# Personal Advances (Hard rule: invoice required, no invoice = blocked!)
# ---------------------------------------------------------------------------

class PersonalAdvanceItemIn(StrictDecimalModel):
    invoice_id: int | None = None
    claim_mode: Literal["expense", "ap_transfer"] = "expense"
    expense_account_id: int | None = None
    target_ap_subledger_id: int | None = None
    business_line_id: int | None = None
    project_id: int | None = None
    amount: Decimal | str | None = None
    memo: str = Field(default="", max_length=300)

    @field_validator("amount", mode="before")
    @classmethod
    def _v_amt(cls, v: object) -> Decimal | None:
        if v is None or v == "":
            return None
        return parse_decimal(v, field_name="amount")


class PersonalAdvanceCreateRequest(StrictDecimalModel):
    entity_id: int
    employee_party_id: int
    claim_date: date
    currency_code: str = Field(default="CNY", min_length=3, max_length=3)
    memo: str = Field(default="", max_length=500)
    items: list[PersonalAdvanceItemIn] = Field(default_factory=list)
    auto_approve: bool = False


class PersonalAdvanceItemOut(StrictDecimalModel):
    id: int
    line_no: int
    invoice_id: int
    invoice_no: str | None = None
    counterparty_name: str | None = None
    claim_mode: str
    expense_account_id: int | None
    expense_account_code: str | None = None
    target_ap_subledger_id: int | None
    business_line_id: int | None
    project_id: int | None
    amount: str
    is_active_binding: bool
    memo: str


class PersonalAdvanceOut(StrictDecimalModel):
    id: int
    advance_no: str
    entity_id: int
    employee_party_id: int
    employee_name: str | None = None
    claim_date: date
    period_ym: str
    currency_code: str
    total_amount: str
    status: str
    employee_subledger_item_id: int | None
    journal_entry_id: int | None
    memo: str
    items: list[PersonalAdvanceItemOut] = Field(default_factory=list)
    created_at: datetime


# ---------------------------------------------------------------------------
# E-Commerce Tax Reconciliation & Unbilled Pool FIFO
# ---------------------------------------------------------------------------

class TaxReconCreateRequest(StrictDecimalModel):
    entity_id: int
    period_ym: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    tax_rate: Decimal | str = Decimal("0.130000")
    taxable_sales_excl_tax: Decimal | str
    blue_output_excl_tax: Decimal | str | None = None
    red_output_excl_tax: Decimal | str | None = None
    evidence_file_id: int | None = None
    note: str = Field(default="", max_length=500)

    @field_validator("tax_rate", "taxable_sales_excl_tax", mode="before")
    @classmethod
    def _v_req(cls, v: object) -> Decimal:
        return parse_decimal(v, field_name="tax_recon_decimal")

    @field_validator("blue_output_excl_tax", "red_output_excl_tax", mode="before")
    @classmethod
    def _v_opt(cls, v: object) -> Decimal | None:
        if v is None or v == "":
            return None
        return parse_decimal(v, field_name="tax_recon_optional_decimal")


class TaxReconConfirmRequest(StrictDecimalModel):
    evidence_file_id: int | None = None
    note: str = Field(default="", max_length=500)


class TaxUnbilledCohortOut(StrictDecimalModel):
    id: int
    entity_id: int
    source_period_ym: str
    tax_rate: str
    original_amount: str
    remaining_amount: str
    reconciliation_period_id: int | None
    note: str
    created_at: datetime


class TaxUnbilledOffsetOut(StrictDecimalModel):
    id: int
    reconciliation_period_id: int
    cohort_id: int
    cohort_source_period_ym: str | None = None
    offset_period_ym: str
    offset_amount: str
    created_at: datetime


class TaxReconPeriodOut(StrictDecimalModel):
    id: int
    entity_id: int
    period_ym: str
    tax_rate: str
    taxable_sales_excl_tax: str
    blue_output_excl_tax: str
    red_output_excl_tax: str
    net_invoiced_excl_tax: str
    unbilled_adjustment: str
    closing_unbilled_pool: str
    unbilled_tax_adjustment: str
    closing_unbilled_tax: str
    evidence_file_id: int | None
    status: str
    journal_entry_id: int | None
    note: str
    offsets: list[TaxUnbilledOffsetOut] = Field(default_factory=list)
    created_at: datetime


class ImportSyncResultOut(StrictDecimalModel):
    batches_scanned: int
    bank_accounts_created: int
    bank_transactions_created: int
    bank_transactions_skipped: int
    invoices_created: int
    invoices_skipped: int
    red_invoices_linked: int
    parties_created: int
