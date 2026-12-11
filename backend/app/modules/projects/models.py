"""Exhibition project domain models.

Accounting facts never live here: the module records business facts (projects,
contracts, budget, funding, payments, expenses) and links invoices claimed in
the business bridge. Money is Decimal with 4 decimal places.
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    text,
    Numeric,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

PROJECT_TYPES = ("exhibition", "meeting", "activity")
MEETING_MODES = ("online", "offline")
PROJECT_STATUSES = ("preparing", "executing", "closing", "settled", "archived", "cancelled")
MEMBER_ROLES = ("lead", "manager", "finance", "staff", "viewer")
CONTRACT_DIRECTIONS = ("income", "expense")
CONTRACT_ROLES = ("income_main", "income_amendment", "expense")
CONTRACT_STATUSES = ("draft", "signed", "performing", "completed", "terminated")
MILESTONE_STATUSES = ("pending", "partial", "done")
PAYMENT_DIRECTIONS = ("in", "out")
PAYER_TYPES = ("company", "project_fund", "employee", "other")
EXPENSE_PAYER_TYPES = (*PAYER_TYPES, "mixed")
REIMBURSEMENT_STATUSES = ("none", "pending", "reimbursed", "self_paid")
TASK_STATUSES = ("todo", "doing", "done", "blocked")

BUDGET_CATEGORIES = (
    "venue",
    "accommodation",
    "booth",
    "equipment",
    "travel",
    "logistics",
    "materials",
    "catering",
    "personnel",
    "photography",
    "entrusted",
    "other",
)


def _in(column: str, values: tuple[str, ...], name: str) -> CheckConstraint:
    allowed = ", ".join(f"'{value}'" for value in values)
    return CheckConstraint(f"{column} IN ({allowed})", name=name)


class ExhibitionProject(Base):
    __tablename__ = "exhibition_projects"
    __table_args__ = (
        UniqueConstraint("entity_id", "project_no", name="uq_exhibition_project_no"),
        _in("project_type", PROJECT_TYPES, "ck_exhibition_project_type"),
        CheckConstraint(
            "meeting_mode IS NULL OR meeting_mode IN ('online', 'offline')",
            name="ck_exhibition_meeting_mode",
        ),
        _in("status", PROJECT_STATUSES, "ck_exhibition_project_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False, index=True)
    business_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("business_lines.id"), nullable=False)
    project_no: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    project_type: Mapped[str] = mapped_column(String(16), default="meeting", nullable=False)
    meeting_mode: Mapped[str | None] = mapped_column(String(8), nullable=True)
    start_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    end_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    customer_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    association_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    organizer_party_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("parties.id"), nullable=True)
    owner_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    city: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    venue: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="preparing", nullable=False, index=True)
    budget_currency: Mapped[str] = mapped_column(String(3), ForeignKey("currencies.code"), default="CNY", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ExhibitionProjectSession(Base):
    """One session of a meeting project.

    The project keeps a single contract and a single set of money records; sessions
    only carry the schedule facts (date, time window, mode, place) so one meeting
    name can run several times without duplicating contracts or amounts.
    """

    __tablename__ = "exhibition_project_sessions"
    __table_args__ = (
        CheckConstraint(
            "meeting_mode IS NULL OR meeting_mode IN ('online', 'offline')",
            name="ck_exhibition_session_meeting_mode",
        ),
        Index("ix_exhibition_session_project_date", "project_id", "session_on"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    session_on: Mapped[date] = mapped_column(Date, nullable=False)
    start_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    end_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    meeting_mode: Mapped[str | None] = mapped_column(String(8), nullable=True)
    city: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    venue: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ExhibitionProjectMember(Base):
    __tablename__ = "exhibition_project_members"
    __table_args__ = (
        UniqueConstraint("project_id", "user_id", name="uq_exhibition_member_project_user"),
        _in("role", MEMBER_ROLES, "ck_exhibition_member_role"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(16), default="staff", nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ExhibitionContract(Base):
    __tablename__ = "exhibition_contracts"
    __table_args__ = (
        UniqueConstraint("project_id", "contract_no", name="uq_exhibition_contract_no"),
        UniqueConstraint("project_id", "id", name="uq_exhibition_contract_project_id_id"),
        ForeignKeyConstraint(
            ["project_id", "parent_contract_id"],
            ["exhibition_contracts.project_id", "exhibition_contracts.id"],
            ondelete="RESTRICT",
            name="fk_exhibition_contract_parent_same_project",
        ),
        Index(
            "uq_exhibition_income_main_per_project",
            "project_id",
            unique=True,
            postgresql_where=text("contract_role = 'income_main'"),
        ),
        _in("direction", CONTRACT_DIRECTIONS, "ck_exhibition_contract_direction"),
        _in("contract_role", CONTRACT_ROLES, "ck_exhibition_contract_role"),
        CheckConstraint(
            "(contract_role = 'expense' AND direction = 'expense' AND parent_contract_id IS NULL) OR "
            "(contract_role = 'income_main' AND direction = 'income' AND parent_contract_id IS NULL) OR "
            "(contract_role = 'income_amendment' AND direction = 'income' AND parent_contract_id IS NOT NULL)",
            name="ck_exhibition_contract_role_direction_parent",
        ),
        _in("status", CONTRACT_STATUSES, "ck_exhibition_contract_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    contract_no: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    party_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("parties.id"), nullable=True)
    direction: Mapped[str] = mapped_column(String(8), nullable=False)
    contract_role: Mapped[str] = mapped_column(String(24), default="expense", nullable=False)
    parent_contract_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    budget_category: Mapped[str] = mapped_column(String(32), default="other", nullable=False)
    signed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    gross_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="draft", nullable=False)
    evidence_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("evidence_files.id"), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ExhibitionContractMilestone(Base):
    __tablename__ = "exhibition_contract_milestones"
    __table_args__ = (_in("status", MILESTONE_STATUSES, "ck_exhibition_milestone_status"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    contract_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("exhibition_contracts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    due_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ExhibitionBudgetLine(Base):
    __tablename__ = "exhibition_budget_lines"
    __table_args__ = (UniqueConstraint("project_id", "category", name="uq_exhibition_budget_category"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    initial_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    approved_adjustment: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ExhibitionFunding(Base):
    __tablename__ = "exhibition_fundings"
    __table_args__ = (UniqueConstraint("project_id","id",name="uq_ex_funding_project_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    investor_name: Mapped[str] = mapped_column(String(128), nullable=False)
    investor_party_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("parties.id"), nullable=True)
    committed_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal("0"), nullable=False)
    share_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    agreement_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("evidence_files.id"), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ExhibitionFundingReceipt(Base):
    __tablename__ = "exhibition_funding_receipts"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    funding_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("exhibition_fundings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    received_on: Mapped[date] = mapped_column(Date, nullable=False)
    account_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    evidence_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("evidence_files.id"), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ExhibitionPayment(Base):
    __tablename__ = "exhibition_payments"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_ex_payment_project_id"),
        _in("direction", PAYMENT_DIRECTIONS, "ck_exhibition_payment_direction"),
        _in("payer_type", PAYER_TYPES, "ck_exhibition_payment_payer"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    contract_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("exhibition_contracts.id"), nullable=True
    )
    session_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("exhibition_project_sessions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    direction: Mapped[str] = mapped_column(String(8), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    paid_on: Mapped[date] = mapped_column(Date, nullable=False)
    payer_type: Mapped[str] = mapped_column(String(16), default="company", nullable=False)
    payer_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    counterparty: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    account_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ExhibitionExpense(Base):
    """Project expense (project_id set) or team shared expense (project_id NULL)."""

    __tablename__ = "exhibition_expenses"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_exhibition_expense_project_id_id"),
        UniqueConstraint("payment_id", name="uq_ex_expense_payment"),
        ForeignKeyConstraint(["project_id","contract_id"], ["exhibition_contracts.project_id","exhibition_contracts.id"],
                             name="fk_ex_expense_contract_project", ondelete="RESTRICT"),
        ForeignKeyConstraint(["project_id","payment_id"], ["exhibition_payments.project_id","exhibition_payments.id"],
                             name="fk_ex_expense_payment_project", ondelete="RESTRICT"),
        CheckConstraint("project_id IS NOT NULL OR (contract_id IS NULL AND payment_id IS NULL)", name="ck_ex_expense_reference_scope"),
        _in("payer_type", EXPENSE_PAYER_TYPES, "ck_exhibition_expense_payer"),
        _in("reimbursement_status", REIMBURSEMENT_STATUSES, "ck_exhibition_expense_reimbursement"),
        CheckConstraint("payer_type <> 'mixed' OR (payer_user_id IS NULL AND reimbursement_status = 'none')",
                        name="ck_exhibition_expense_mixed_payer"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False, index=True)
    business_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("business_lines.id"), nullable=False)
    project_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=True, index=True
    )
    contract_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    payment_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    session_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("exhibition_project_sessions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    category: Mapped[str] = mapped_column(String(32), default="other", nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    incurred_on: Mapped[date] = mapped_column(Date, nullable=False)
    description: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    payer_type: Mapped[str] = mapped_column(String(16), default="company", nullable=False)
    payer_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    reimbursement_status: Mapped[str] = mapped_column(String(16), default="none", nullable=False)
    evidence_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("evidence_files.id"), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ExhibitionExpensePayerSplit(Base):
    """Exact payer shares for an expense; the expense and invoice remain single records."""
    __tablename__ = "exhibition_expense_payer_splits"
    __table_args__ = (
        UniqueConstraint("expense_id", "id", name="uq_ex_expense_split_expense_id"),
        ForeignKeyConstraint(["expense_id"], ["exhibition_expenses.id"], ondelete="CASCADE",
                             name="fk_ex_expense_split_expense"),
        CheckConstraint("payer_type IN ('company','project_fund','employee','other')", name="ck_ex_expense_split_payer"),
        CheckConstraint("amount > 0", name="ck_ex_expense_split_positive"),
        CheckConstraint("reimbursement_intent IN ('none','pending','self_paid')", name="ck_ex_expense_split_intent"),
        CheckConstraint(
            "(payer_type = 'employee' AND payer_user_id IS NOT NULL AND reimbursement_intent IN ('pending','self_paid')) "
            "OR (payer_type <> 'employee' AND payer_user_id IS NULL AND reimbursement_intent = 'none')",
            name="ck_ex_expense_split_payer_intent"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    expense_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    payer_type: Mapped[str] = mapped_column(String(16), nullable=False)
    payer_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    reimbursement_intent: Mapped[str] = mapped_column(String(16), default="none", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ExhibitionExpensePaymentRef(Base):
    """Reuse a verified project payment without copying its bank/ledger facts."""
    __tablename__ = "exhibition_expense_payment_refs"
    __table_args__ = (
        UniqueConstraint("payment_id",name="uq_ex_expense_payment_ref"),
        ForeignKeyConstraint(["project_id","expense_id"],["exhibition_expenses.project_id","exhibition_expenses.id"],name="fk_ex_exp_pay_expense"),
        ForeignKeyConstraint(["project_id","payment_id"],["exhibition_payments.project_id","exhibition_payments.id"],name="fk_ex_exp_pay_payment"),
    )
    expense_id: Mapped[int] = mapped_column(BigInteger,primary_key=True)
    payment_id: Mapped[int] = mapped_column(BigInteger,primary_key=True)
    project_id: Mapped[int] = mapped_column(BigInteger,nullable=False)


class ExhibitionTask(Base):
    __tablename__ = "exhibition_tasks"
    __table_args__ = (_in("status", TASK_STATUSES, "ck_exhibition_task_status"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    assignee_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    due_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="todo", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ExhibitionTargetLink(Base):
    """Bind a business-bridge classification target to a real project/contract.

    Targets are the bridge's own identity; this table never duplicates targets
    and keeps the bridge as the only invoice-claim authority.
    """

    __tablename__ = "exhibition_target_links"
    __table_args__ = (UniqueConstraint("target_id", name="uq_exhibition_target_link_target"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    target_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("biz_classification_targets.id"), nullable=False, index=True
    )
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    contract_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("exhibition_contracts.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ExhibitionInvoiceLink(Base):
    """Project-side association of a claimed invoice to a contract or expense."""

    __tablename__ = "exhibition_invoice_links"
    __table_args__ = (
        UniqueConstraint("claim_id", name="uq_exhibition_invoice_link_claim"),
        ForeignKeyConstraint(
            ["project_id", "contract_id"],
            ["exhibition_contracts.project_id", "exhibition_contracts.id"],
            ondelete="RESTRICT",
            name="fk_exhibition_invoice_link_contract_same_project",
        ),
        ForeignKeyConstraint(
            ["project_id", "expense_id"],
            ["exhibition_expenses.project_id", "exhibition_expenses.id"],
            ondelete="RESTRICT",
            name="fk_exhibition_invoice_link_expense_same_project",
        ),
        CheckConstraint("project_id IS NOT NULL OR (expense_id IS NOT NULL AND contract_id IS NULL)",
                        name="ck_ex_invoice_link_team_scope"),
        CheckConstraint("contract_id IS NULL OR expense_id IS NULL", name="ck_exhibition_invoice_link_one_target"),
        CheckConstraint("payer_type IN ('company','project_fund','employee','other','mixed')", name="ck_ex_invoice_link_payer_type"),
        CheckConstraint("reimbursement_intent IN ('none','pending','self_paid')", name="ck_ex_invoice_link_reimbursement_intent"),
        CheckConstraint(
            "(payer_type = 'employee' AND payer_user_id IS NOT NULL AND reimbursement_intent IN ('pending','self_paid')) "
            "OR (payer_type <> 'employee' AND payer_user_id IS NULL AND reimbursement_intent = 'none')",
            name="ck_ex_invoice_link_payer_intent",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    project_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=True, index=True
    )
    claim_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("biz_invoice_classifications.id"), nullable=False, index=True
    )
    contract_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("exhibition_contracts.id"), nullable=True
    )
    expense_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("exhibition_expenses.id"), nullable=True
    )
    account_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    payer_type: Mapped[str] = mapped_column(String(16), default="company", nullable=False)
    payer_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    reimbursement_intent: Mapped[str] = mapped_column(String(16), default="none", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ExhibitionFundingPayout(Base):
    """Agreed return/distribution. Actual cash only comes from a finance link."""
    __tablename__ = "exhibition_funding_payouts"
    __table_args__ = (
        ForeignKeyConstraint(["project_id","funding_id"],["exhibition_fundings.project_id","exhibition_fundings.id"],name="fk_ex_payout_funding_project"),
        CheckConstraint("kind IN ('principal_return','profit_distribution')", name="ck_ex_payout_kind"),
        CheckConstraint("amount > 0", name="ck_ex_payout_positive"),
        CheckConstraint("(cancelled_at IS NULL AND cancelled_by IS NULL AND cancel_reason IS NULL) OR (cancelled_at IS NOT NULL AND cancelled_by IS NOT NULL AND cancel_reason IS NOT NULL)", name="ck_ex_payout_cancel"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    funding_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    project_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("exhibition_projects.id"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(20,4), nullable=False)
    planned_on: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class ExhibitionFinanceLink(Base):
    """References central finance facts; never stores a second financial amount."""
    __tablename__ = "exhibition_finance_links"
    __table_args__ = (
        *[Index("uq_ex_fin_link_active_" + key, key, unique=True,
                postgresql_where=text("released_at IS NULL AND " + key + " IS NOT NULL"))
          for key in ("bank_tx_id", "advance_item_id", "payment_id", "payout_id")],
        Index("ix_ex_fin_link_funding", "funding_id"),
        Index("uq_ex_fin_link_active_expense_advance","expense_id",unique=True,
              postgresql_where=text("released_at IS NULL AND expense_id IS NOT NULL AND expense_split_id IS NULL AND advance_item_id IS NOT NULL")),
        Index("uq_ex_fin_link_active_split_advance","expense_split_id",unique=True,
              postgresql_where=text("released_at IS NULL AND expense_split_id IS NOT NULL AND advance_item_id IS NOT NULL")),
        Index("ix_ex_fin_link_expense","expense_id"),
        ForeignKeyConstraint(["expense_id", "expense_split_id"],
                             ["exhibition_expense_payer_splits.expense_id", "exhibition_expense_payer_splits.id"],
                             name="fk_ex_fin_link_expense_split"),
        CheckConstraint("expense_split_id IS NULL OR (expense_id IS NOT NULL AND payout_id IS NULL AND funding_id IS NULL AND payment_id IS NULL)",
                        name="ck_ex_fin_link_split_scope"),
        CheckConstraint(
            "(payout_id IS NULL AND ((bank_tx_id IS NOT NULL AND advance_item_id IS NULL AND expense_id IS NULL "
            "AND ((funding_id IS NOT NULL AND payment_id IS NULL) OR (funding_id IS NULL AND payment_id IS NOT NULL))) "
            "OR (bank_tx_id IS NULL AND advance_item_id IS NOT NULL AND expense_id IS NOT NULL "
            "AND funding_id IS NULL AND payment_id IS NULL) "
            "OR (bank_tx_id IS NOT NULL AND advance_item_id IS NULL AND expense_id IS NOT NULL AND funding_id IS NULL AND payment_id IS NULL))) "
            "OR (payout_id IS NOT NULL AND bank_tx_id IS NOT NULL AND advance_item_id IS NULL AND funding_id IS NULL AND payment_id IS NULL AND expense_id IS NULL)", name="ck_exhibition_finance_link_target"
        ),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    funding_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("exhibition_fundings.id"), nullable=True)
    payment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("exhibition_payments.id"), nullable=True)
    expense_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("exhibition_expenses.id"), nullable=True)
    expense_split_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    payout_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("exhibition_funding_payouts.id"), nullable=True)
    bank_tx_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("bank_transactions.id"), nullable=True)
    advance_item_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("personal_advance_items.id"), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    released_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    release_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class ExhibitionCostTarget(Base):
    """Stable team/person destination in the existing business-bridge targets."""
    __tablename__ = "exhibition_cost_targets"
    __table_args__ = (
        CheckConstraint("(kind='team' AND person_user_id IS NULL) OR (kind='personal' AND person_user_id IS NOT NULL)", name="ck_ex_cost_target_kind"),
        Index("uq_ex_cost_team", "entity_id", "business_line_id", unique=True, postgresql_where=text("kind='team'")),
        Index("uq_ex_cost_person", "entity_id", "business_line_id", "person_user_id", unique=True, postgresql_where=text("kind='personal'")),
    )
    target_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("biz_classification_targets.id"), primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=False)
    business_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("business_lines.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    person_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)


class ExhibitionCostClaim(Base):
    """Only purpose and payment intent. Signed amounts stay on bridge claims."""
    __tablename__ = "exhibition_cost_claims"
    __table_args__ = (
        CheckConstraint("payer_type IN ('company','project_fund','employee','other')", name="ck_ex_cost_claim_payer"),
        CheckConstraint("(payer_type='employee' AND payer_user_id IS NOT NULL AND reimbursement_intent IN ('pending','self_paid')) OR (payer_type<>'employee' AND payer_user_id IS NULL AND reimbursement_intent='none')", name="ck_ex_cost_claim_intent"),
    )
    claim_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("biz_invoice_classifications.id"), primary_key=True)
    purpose: Mapped[str] = mapped_column(String(300), nullable=False)
    payer_type: Mapped[str] = mapped_column(String(16), nullable=False)
    payer_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    reimbursement_intent: Mapped[str] = mapped_column(String(16), nullable=False)

