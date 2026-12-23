from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class BankAccount(Base):
    __tablename__ = "bank_accounts"
    __table_args__ = (UniqueConstraint("entity_id", "account_code", name="uq_bank_accounts_entity_code"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False, index=True)
    account_code: Mapped[str] = mapped_column(String(48), nullable=False)
    account_name: Mapped[str] = mapped_column(String(128), nullable=False)
    bank_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    account_number_mask: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), ForeignKey("currencies.code"), default="CNY", nullable=False)
    gl_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("accounts.id"), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class BankStatement(Base):
    __tablename__ = "bank_statements"
    __table_args__ = (
        UniqueConstraint("bank_account_id", "period_ym", name="uq_bank_statements_acct_period"),
        CheckConstraint("status IN ('draft', 'reconciled')", name="ck_bank_statements_status_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    bank_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("bank_accounts.id"), nullable=False)
    period_ym: Mapped[str] = mapped_column(String(7), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), ForeignKey("currencies.code"), nullable=False)
    opening_balance: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    closing_balance: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    evidence_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("evidence_files.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class BankTransaction(Base):
    __tablename__ = "bank_transactions"
    __table_args__ = (
        UniqueConstraint("entity_id", "source_system", "source_key", name="uq_bank_tx_entity_source_key"),
        CheckConstraint("direction IN ('in', 'out')", name="ck_bank_tx_direction_valid"),
        CheckConstraint("amount > 0", name="ck_bank_tx_amount_positive"),
        CheckConstraint(
            "claim_status IN ('unclaimed', 'pending_approval', 'claimed_subledger', 'claimed_suspense', "
            "'claimed_direct', 'claimed_transfer', 'ignored')",
            name="ck_bank_tx_claim_status_valid",
        ),
        CheckConstraint(
            "accounting_mode IS NULL OR accounting_mode IN "
            "('subledger', 'direct', 'internal_transfer', 'suspense')",
            name="ck_bank_tx_accounting_mode_valid",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    bank_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("bank_accounts.id"), nullable=False, index=True)
    import_batch_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("import_batches.id"), nullable=True)
    evidence_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("evidence_files.id"), nullable=True)
    tx_date: Mapped[date] = mapped_column(Date, nullable=False)
    period_ym: Mapped[str] = mapped_column(String(7), nullable=False)
    direction: Mapped[str] = mapped_column(String(8), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), ForeignKey("currencies.code"), nullable=False)
    raw_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    counterparty_raw: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    raw_account_ref: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    source_system: Mapped[str] = mapped_column(String(40), default="import", nullable=False)
    source_key: Mapped[str] = mapped_column(String(128), nullable=False)

    claim_status: Mapped[str] = mapped_column(String(24), default="unclaimed", nullable=False, index=True)
    accounting_mode: Mapped[str | None] = mapped_column(String(24), nullable=True, index=True)
    counter_bank_account_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("bank_accounts.id"), nullable=True
    )
    business_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("business_lines.id"), nullable=True)
    project_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    party_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("parties.id"), nullable=True)
    claimed_subledger_item_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("subledger_items.id"), nullable=True
    )
    subledger_settlement_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("subledger_settlements.id"), nullable=True
    )
    journal_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("journal_entries.id"), nullable=True)
    processing_memo: Mapped[str] = mapped_column(Text, default="", nullable=False)
    claimed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("entity_id", "direction", "invoice_no", name="uq_invoices_entity_dir_no"),
        CheckConstraint("direction IN ('input', 'output')", name="ck_invoices_direction_valid"),
        CheckConstraint(
            "tax_status IN ('pending', 'verified_deductible', 'non_deductible', 'void')",
            name="ck_invoices_tax_status_valid",
        ),
        CheckConstraint("exchange_rate > 0", name="ck_invoices_rate_positive"),
        CheckConstraint(
            "(is_red = false AND total_amount > 0) OR (is_red = true AND total_amount < 0)",
            name="ck_invoices_red_sign",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    direction: Mapped[str] = mapped_column(String(12), nullable=False)
    invoice_no: Mapped[str] = mapped_column(String(64), nullable=False)
    invoice_code: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    invoice_type: Mapped[str] = mapped_column(String(64), default="数电普通发票", nullable=False)
    is_red: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    original_invoice_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("invoices.id"), nullable=True)
    original_invoice_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    issue_date: Mapped[date] = mapped_column(Date, nullable=False)
    period_ym: Mapped[str] = mapped_column(String(7), nullable=False)
    party_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("parties.id"), nullable=True, index=True)
    counterparty_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), ForeignKey("currencies.code"), default="CNY", nullable=False)
    exchange_rate: Mapped[Decimal] = mapped_column(Numeric(20, 8), default=Decimal("1"), nullable=False)
    amount_excl_tax: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    base_amount_excl_tax: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    base_tax_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    base_total_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    tax_status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False, index=True)
    tax_cert_period_ym: Mapped[str | None] = mapped_column(String(7), nullable=True)
    tax_cert_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    tax_cert_evidence_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("evidence_files.id"), nullable=True)
    business_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("business_lines.id"), nullable=True)
    project_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    source_order_refs: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    remark: Mapped[str] = mapped_column(Text, default="", nullable=False)
    import_batch_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("import_batches.id"), nullable=True)
    evidence_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("evidence_files.id"), nullable=True)
    journal_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("journal_entries.id"), nullable=True)
    source_system: Mapped[str] = mapped_column(String(40), default="import", nullable=False)
    source_key: Mapped[str] = mapped_column(String(128), nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class InvoiceLine(Base):
    __tablename__ = "invoice_lines"
    __table_args__ = (
        UniqueConstraint("invoice_id", "line_no", name="uq_invoice_lines_inv_lineno"),
        CheckConstraint("tax_rate >= 0 AND tax_rate <= 1", name="ck_invoice_lines_tax_rate_range"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    invoice_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    item_name: Mapped[str] = mapped_column(String(255), default="默认应税明细", nullable=False)
    spec: Mapped[str | None] = mapped_column(String(120), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(30), nullable=True)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(10, 6), default=Decimal("0.130000"), nullable=False)
    tax_treatment: Mapped[str | None] = mapped_column(String(24), nullable=True)
    amount_excl_tax: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)


class InvoiceTaxEvent(Base):
    __tablename__ = "invoice_tax_events"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    invoice_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    from_status: Mapped[str] = mapped_column(String(24), nullable=False)
    to_status: Mapped[str] = mapped_column(String(24), nullable=False)
    event_date: Mapped[date] = mapped_column(Date, nullable=False)
    tax_period_ym: Mapped[str] = mapped_column(String(7), nullable=False)
    evidence_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("evidence_files.id"), nullable=True)
    approval_request_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("approval_requests.id"), nullable=True
    )
    journal_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("journal_entries.id"), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class InvoiceSubledgerLink(Base):
    __tablename__ = "invoice_subledger_links"
    __table_args__ = (CheckConstraint("linked_amount > 0", name="ck_inv_subledger_links_amt_pos"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    invoice_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subledger_item_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("subledger_items.id", ondelete="CASCADE"), nullable=False, index=True
    )
    linked_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    memo: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class OperatingExpense(Base):
    __tablename__ = "operating_expenses"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_operating_expenses_amount_positive"),
        CheckConstraint("allocated_amount >= 0 AND allocated_amount <= amount", name="ck_operating_expenses_alloc_range"),
        CheckConstraint(
            "allocation_status IN ('unallocated', 'partial', 'allocated')",
            name="ck_operating_expenses_alloc_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    expense_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    expense_date: Mapped[date] = mapped_column(Date, nullable=False)
    period_ym: Mapped[str] = mapped_column(String(7), nullable=False)
    account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("accounts.id"), nullable=False)
    business_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("business_lines.id"), nullable=True)
    party_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("parties.id"), nullable=True)
    invoice_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("invoices.id"), nullable=True)
    currency_code: Mapped[str] = mapped_column(String(3), ForeignKey("currencies.code"), default="CNY", nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    allocated_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    allocation_status: Mapped[str] = mapped_column(String(16), default="unallocated", nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    journal_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("journal_entries.id"), nullable=True)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ExpenseAllocation(Base):
    __tablename__ = "expense_allocations"
    __table_args__ = (
        CheckConstraint("allocated_amount > 0", name="ck_expense_allocations_amt_positive"),
        CheckConstraint("allocation_ratio > 0 AND allocation_ratio <= 1", name="ck_expense_allocations_ratio_range"),
        CheckConstraint("status IN ('active', 'recalled')", name="ck_expense_allocations_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    allocation_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    expense_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("operating_expenses.id"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    allocation_date: Mapped[date] = mapped_column(Date, nullable=False)
    period_ym: Mapped[str] = mapped_column(String(7), nullable=False)
    target_business_line_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("business_lines.id"), nullable=True
    )
    target_project_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    allocation_ratio: Mapped[Decimal] = mapped_column(Numeric(10, 6), nullable=False)
    allocated_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    journal_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("journal_entries.id"), nullable=True)
    recall_journal_entry_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("journal_entries.id"), nullable=True
    )
    memo: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    recalled_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    recalled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PersonalAdvance(Base):
    __tablename__ = "personal_advances"
    __table_args__ = (
        CheckConstraint("total_amount > 0", name="ck_personal_advances_amount_positive"),
        CheckConstraint(
            "status IN ('draft', 'pending_approval', 'posted', 'settled', 'rejected')",
            name="ck_personal_advances_status_valid",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    advance_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    employee_party_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("parties.id"), nullable=False)
    claim_date: Mapped[date] = mapped_column(Date, nullable=False)
    period_ym: Mapped[str] = mapped_column(String(7), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), ForeignKey("currencies.code"), default="CNY", nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False)
    employee_subledger_item_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("subledger_items.id"), nullable=True
    )
    journal_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("journal_entries.id"), nullable=True)
    memo: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    posted_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class PersonalAdvanceItem(Base):
    __tablename__ = "personal_advance_items"
    expense_split_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("exhibition_expense_payer_splits.id", ondelete="SET NULL"), nullable=True
    )
    __table_args__ = (
        UniqueConstraint("advance_id", "line_no", name="uq_personal_advance_items_lineno"),
        CheckConstraint("amount > 0", name="ck_personal_advance_items_amt_pos"),
        CheckConstraint("claim_mode IN ('expense', 'ap_transfer')", name="ck_personal_advance_items_mode"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    advance_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("personal_advances.id", ondelete="CASCADE"), nullable=False, index=True
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    invoice_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("invoices.id"), nullable=False)
    claim_mode: Mapped[str] = mapped_column(String(20), default="expense", nullable=False)
    expense_account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("accounts.id"), nullable=True)
    target_ap_subledger_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("subledger_items.id"), nullable=True
    )
    business_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("business_lines.id"), nullable=True)
    project_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    is_active_binding: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    memo: Mapped[str] = mapped_column(Text, default="", nullable=False)


class TaxReconciliationPeriod(Base):
    __tablename__ = "tax_reconciliation_periods"
    __table_args__ = (
        UniqueConstraint("entity_id", "period_ym", "tax_rate", name="uq_tax_recon_entity_period_rate"),
        CheckConstraint("status IN ('draft', 'confirmed')", name="ck_tax_recon_status_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    period_ym: Mapped[str] = mapped_column(String(7), nullable=False)
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(10, 6), default=Decimal("0.130000"), nullable=False)
    taxable_sales_excl_tax: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    blue_output_excl_tax: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    red_output_excl_tax: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    net_invoiced_excl_tax: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    unbilled_adjustment: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    closing_unbilled_pool: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    evidence_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("evidence_files.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="draft", nullable=False)
    journal_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("journal_entries.id"), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class TaxUnbilledCohort(Base):
    __tablename__ = "tax_unbilled_cohorts"
    __table_args__ = (
        CheckConstraint("original_amount > 0", name="ck_tax_cohorts_orig_positive"),
        CheckConstraint("remaining_amount >= 0 AND remaining_amount <= original_amount", name="ck_tax_cohorts_rem_range"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    source_period_ym: Mapped[str] = mapped_column(String(7), nullable=False)
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(10, 6), nullable=False)
    original_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    remaining_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    reconciliation_period_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("tax_reconciliation_periods.id"), nullable=True
    )
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class TaxUnbilledOffset(Base):
    __tablename__ = "tax_unbilled_offsets"
    __table_args__ = (CheckConstraint("offset_amount > 0", name="ck_tax_offsets_amt_positive"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    reconciliation_period_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("tax_reconciliation_periods.id"), nullable=False, index=True
    )
    cohort_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tax_unbilled_cohorts.id"), nullable=False, index=True)
    offset_period_ym: Mapped[str] = mapped_column(String(7), nullable=False)
    offset_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class BankTxAllocation(Base):
    """One accounting line of a bank transaction.

    A single-account claim writes exactly one row; a split claim writes N rows whose amounts must sum
    exactly to the original transaction amount (validated in the service layer, never rounded away).
    """

    __tablename__ = "bank_tx_allocations"
    __table_args__ = (
        UniqueConstraint("bank_tx_id", "line_no", name="uq_bank_tx_allocations_tx_line"),
        CheckConstraint("amount > 0", name="ck_bank_tx_allocations_amount_positive"),
        CheckConstraint("line_no >= 1", name="ck_bank_tx_allocations_line_no_positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    bank_tx_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("bank_transactions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("accounts.id"), nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    business_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("business_lines.id"), nullable=True)
    project_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    party_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("parties.id"), nullable=True)
    memo: Mapped[str] = mapped_column(Text, default="", nullable=False)
    journal_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("journal_entries.id"), nullable=True)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

class TaxSupplementLink(Base):
    __tablename__ = "tax_supplement_links"
    __table_args__ = (
        UniqueConstraint("invoice_id", "cohort_id", "sales_reference", name="uq_tax_supplement_link"),
        CheckConstraint("amount > 0", name="ck_tax_supplement_positive"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    invoice_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("invoices.id"), nullable=False, index=True)
    cohort_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tax_unbilled_cohorts.id"), nullable=False, index=True)
    reconciliation_period_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tax_reconciliation_periods.id"), nullable=False)
    sales_order_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("sales_order_ledger.id"), nullable=True)
    sales_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
