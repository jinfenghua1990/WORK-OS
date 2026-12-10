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


class Account(Base):
    """Standard Chart of Accounts (CAS-aligned, auxiliary dimensions)."""

    __tablename__ = "accounts"
    __table_args__ = (
        CheckConstraint(
            "category IN ('asset', 'liability', 'equity', 'cost', 'revenue', 'expense', 'suspense')",
            name="category_valid",
        ),
        CheckConstraint("normal_side IN ('debit', 'credit')", name="normal_side_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    normal_side: Mapped[str] = mapped_column(String(8), nullable=False)
    parent_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    requires_party: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    requires_business_line: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    requires_project: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class AccountingPeriod(Base):
    """Accounting period with hard-close write lock per entity."""

    __tablename__ = "accounting_periods"
    __table_args__ = (
        UniqueConstraint("entity_id", "period_ym", name="uq_accounting_period_entity_ym"),
        CheckConstraint("status IN ('open', 'closing_pending', 'closed')", name="status_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False, index=True)
    period_ym: Mapped[str] = mapped_column(String(7), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="open", nullable=False, index=True)
    is_opening: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    locked_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    close_checklist_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class JournalEntry(Base):
    """Double-entry journal header (immutable once posted; reversal-only corrections)."""

    __tablename__ = "journal_entries"
    __table_args__ = (
        CheckConstraint("entry_type IN ('opening', 'auto', 'manual', 'reversal')", name="type_valid"),
        CheckConstraint("status IN ('draft', 'posted', 'reversed')", name="status_valid"),
        CheckConstraint("status = 'draft' OR total_base_debit = total_base_credit", name="posted_balanced"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entry_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    period_ym: Mapped[str] = mapped_column(String(7), nullable=False)
    entry_type: Mapped[str] = mapped_column(String(20), default="manual", nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    source_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="draft", nullable=False, index=True)
    total_base_debit: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    total_base_credit: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    evidence_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("evidence_files.id"), nullable=True)
    reversed_by_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("journal_entries.id"), nullable=True)
    reverses_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("journal_entries.id"), nullable=True)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    posted_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class JournalLine(Base):
    """Double-entry journal line with original & base currency Decimal precision."""

    __tablename__ = "journal_lines"
    __table_args__ = (
        UniqueConstraint("entry_id", "line_no", name="uq_journal_lines_entry_lineno"),
        CheckConstraint("orig_debit >= 0 AND orig_credit >= 0", name="orig_nonneg"),
        CheckConstraint("base_debit >= 0 AND base_credit >= 0", name="base_nonneg"),
        CheckConstraint("exchange_rate > 0", name="rate_positive"),
        CheckConstraint("NOT (orig_debit > 0 AND orig_credit > 0)", name="single_side"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entry_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("journal_entries.id", ondelete="CASCADE"), nullable=False, index=True
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("accounts.id"), nullable=False, index=True)
    business_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("business_lines.id"), nullable=True)
    project_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    party_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("parties.id"), nullable=True, index=True)
    memo: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), ForeignKey("currencies.code"), nullable=False)
    orig_debit: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    orig_credit: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    exchange_rate: Mapped[Decimal] = mapped_column(Numeric(20, 8), default=Decimal("1"), nullable=False)
    rate_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    rate_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    base_debit: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    base_credit: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)


class SubledgerItem(Base):
    """Unified AR / AP / Employee AP / Advance subledger item."""

    __tablename__ = "subledger_items"
    __table_args__ = (
        CheckConstraint("item_type IN ('ar', 'ap', 'employee_ap', 'advance_in', 'advance_out')", name="type_valid"),
        CheckConstraint("status IN ('open', 'partial', 'settled', 'cancelled')", name="status_valid"),
        CheckConstraint("orig_amount > 0 AND base_amount > 0", name="amount_positive"),
        CheckConstraint("exchange_rate > 0", name="rate_positive"),
        CheckConstraint("settled_orig_amount >= 0 AND settled_orig_amount <= orig_amount", name="settled_range"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    item_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    item_type: Mapped[str] = mapped_column(String(24), nullable=False)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    business_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("business_lines.id"), nullable=True)
    party_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("parties.id"), nullable=False, index=True)
    account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("accounts.id"), nullable=False)
    source_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    doc_date: Mapped[date] = mapped_column(Date, nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    currency_code: Mapped[str] = mapped_column(String(3), ForeignKey("currencies.code"), nullable=False)
    orig_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    exchange_rate: Mapped[Decimal] = mapped_column(Numeric(20, 8), default=Decimal("1"), nullable=False)
    base_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    settled_orig_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    settled_base_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False, index=True)
    journal_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("journal_entries.id"), nullable=True)
    memo: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class SubledgerSettlement(Base):
    """Settlement record with realized FX gain/loss and linked balanced journal entry."""

    __tablename__ = "subledger_settlements"
    __table_args__ = (
        CheckConstraint("settled_orig_amount > 0", name="orig_positive"),
        CheckConstraint("settlement_rate > 0", name="rate_positive"),
        CheckConstraint("bank_base_amount > 0 AND book_base_amount > 0", name="base_positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    settlement_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    subledger_item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("subledger_items.id"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    settlement_date: Mapped[date] = mapped_column(Date, nullable=False)
    period_ym: Mapped[str] = mapped_column(String(7), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), ForeignKey("currencies.code"), nullable=False)
    settled_orig_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    settlement_rate: Mapped[Decimal] = mapped_column(Numeric(20, 8), default=Decimal("1"), nullable=False)
    bank_base_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    book_base_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    realized_fx_diff: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    cash_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("accounts.id"), nullable=False)
    fx_account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("accounts.id"), nullable=True)
    journal_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("journal_entries.id"), nullable=True)
    memo: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ApprovalRequest(Base):
    """Dual-person approval queue enforcing approved_by <> requested_by at DB level."""

    __tablename__ = "approval_requests"
    __table_args__ = (
        CheckConstraint(
            "approval_type IN ('period_close', 'manual_journal', 'opening_journal', 'bank_settlement', "
            "'tax_cert_change', 'personal_advance_post', 'bank_tx_direct', 'bank_tx_transfer', 'bank_tx_reclass')",
            name="type_valid",
        ),
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'cancelled')", name="status_valid"),
        CheckConstraint("approved_by IS NULL OR approved_by <> requested_by", name="no_self_approval"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    request_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    entity_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=True)
    approval_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_type: Mapped[str] = mapped_column(String(48), nullable=False)
    target_id: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False, index=True)
    requested_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    request_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    approved_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
