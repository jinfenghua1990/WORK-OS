"""Exhibition project framework: archives, members, contracts, budget,
funding, payments, expenses, tasks and invoice links.

Revision ID: 0014_exhibition_core
Revises: 0013_biz_claim_release
Create Date: 2026-12-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0014_exhibition_core"
down_revision = "0013_biz_claim_release"
branch_labels = None
depends_on = None


def _check(column: str, values: tuple[str, ...], name: str) -> sa.CheckConstraint:
    allowed = ", ".join(f"'{value}'" for value in values)
    return sa.CheckConstraint(f"{column} IN ({allowed})", name=name)


def upgrade() -> None:
    op.create_table(
        "exhibition_projects",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("business_line_id", sa.BigInteger(), sa.ForeignKey("business_lines.id"), nullable=False),
        sa.Column("project_no", sa.String(32), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("project_type", sa.String(16), nullable=False, server_default="exhibition"),
        sa.Column("organizer_party_id", sa.BigInteger(), sa.ForeignKey("parties.id"), nullable=True),
        sa.Column("owner_user_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("starts_on", sa.Date(), nullable=True),
        sa.Column("ends_on", sa.Date(), nullable=True),
        sa.Column("city", sa.String(64), nullable=False, server_default=""),
        sa.Column("venue", sa.String(200), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False, server_default="preparing"),
        sa.Column("budget_currency", sa.String(3), sa.ForeignKey("currencies.code"), nullable=False, server_default="CNY"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("entity_id", "project_no", name="uq_exhibition_project_no"),
        _check("project_type", ("exhibition", "meeting", "activity"), "ck_exhibition_project_type"),
        _check("status", ("preparing", "executing", "closing", "settled", "archived", "cancelled"), "ck_exhibition_project_status"),
    )
    op.create_index("ix_exhibition_projects_entity_id", "exhibition_projects", ["entity_id"])
    op.create_index("ix_exhibition_projects_status", "exhibition_projects", ["status"])

    op.create_table(
        "exhibition_project_members",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("project_id", sa.BigInteger(), sa.ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("role", sa.String(16), nullable=False, server_default="staff"),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("project_id", "user_id", name="uq_exhibition_member_project_user"),
        _check("role", ("lead", "manager", "finance", "staff", "viewer"), "ck_exhibition_member_role"),
    )
    op.create_index("ix_exhibition_project_members_project_id", "exhibition_project_members", ["project_id"])
    op.create_index("ix_exhibition_project_members_user_id", "exhibition_project_members", ["user_id"])

    op.create_table(
        "exhibition_contracts",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("project_id", sa.BigInteger(), sa.ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("contract_no", sa.String(64), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("party_id", sa.BigInteger(), sa.ForeignKey("parties.id"), nullable=True),
        sa.Column("direction", sa.String(8), nullable=False),
        sa.Column("budget_category", sa.String(32), nullable=False, server_default="other"),
        sa.Column("signed_on", sa.Date(), nullable=True),
        sa.Column("gross_amount", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("evidence_file_id", sa.BigInteger(), sa.ForeignKey("evidence_files.id"), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("project_id", "contract_no", name="uq_exhibition_contract_no"),
        _check("direction", ("income", "expense"), "ck_exhibition_contract_direction"),
        _check("status", ("draft", "signed", "performing", "completed", "terminated"), "ck_exhibition_contract_status"),
    )
    op.create_index("ix_exhibition_contracts_project_id", "exhibition_contracts", ["project_id"])

    op.create_table(
        "exhibition_contract_milestones",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("contract_id", sa.BigInteger(), sa.ForeignKey("exhibition_contracts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=True),
        sa.Column("amount", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        _check("status", ("pending", "partial", "done"), "ck_exhibition_milestone_status"),
    )
    op.create_index("ix_exhibition_contract_milestones_contract_id", "exhibition_contract_milestones", ["contract_id"])

    op.create_table(
        "exhibition_budget_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("project_id", sa.BigInteger(), sa.ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("category", sa.String(32), nullable=False),
        sa.Column("initial_amount", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("approved_adjustment", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("updated_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("project_id", "category", name="uq_exhibition_budget_category"),
    )
    op.create_index("ix_exhibition_budget_lines_project_id", "exhibition_budget_lines", ["project_id"])

    op.create_table(
        "exhibition_fundings",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("project_id", sa.BigInteger(), sa.ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("investor_name", sa.String(128), nullable=False),
        sa.Column("investor_party_id", sa.BigInteger(), sa.ForeignKey("parties.id"), nullable=True),
        sa.Column("committed_amount", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("share_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("agreement_file_id", sa.BigInteger(), sa.ForeignKey("evidence_files.id"), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_exhibition_fundings_project_id", "exhibition_fundings", ["project_id"])

    op.create_table(
        "exhibition_funding_receipts",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("funding_id", sa.BigInteger(), sa.ForeignKey("exhibition_fundings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("received_on", sa.Date(), nullable=False),
        sa.Column("account_name", sa.String(128), nullable=False, server_default=""),
        sa.Column("evidence_file_id", sa.BigInteger(), sa.ForeignKey("evidence_files.id"), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_exhibition_funding_receipts_funding_id", "exhibition_funding_receipts", ["funding_id"])

    op.create_table(
        "exhibition_payments",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("project_id", sa.BigInteger(), sa.ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("contract_id", sa.BigInteger(), sa.ForeignKey("exhibition_contracts.id"), nullable=True),
        sa.Column("direction", sa.String(8), nullable=False),
        sa.Column("amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("paid_on", sa.Date(), nullable=False),
        sa.Column("payer_type", sa.String(16), nullable=False, server_default="company"),
        sa.Column("payer_user_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("counterparty", sa.String(128), nullable=False, server_default=""),
        sa.Column("account_name", sa.String(128), nullable=False, server_default=""),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        _check("direction", ("in", "out"), "ck_exhibition_payment_direction"),
        _check("payer_type", ("company", "project_fund", "employee", "other"), "ck_exhibition_payment_payer"),
    )
    op.create_index("ix_exhibition_payments_project_id", "exhibition_payments", ["project_id"])

    op.create_table(
        "exhibition_expenses",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("business_line_id", sa.BigInteger(), sa.ForeignKey("business_lines.id"), nullable=False),
        sa.Column("project_id", sa.BigInteger(), sa.ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=True),
        sa.Column("category", sa.String(32), nullable=False, server_default="other"),
        sa.Column("amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("incurred_on", sa.Date(), nullable=False),
        sa.Column("description", sa.String(300), nullable=False, server_default=""),
        sa.Column("payer_type", sa.String(16), nullable=False, server_default="company"),
        sa.Column("payer_user_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("reimbursement_status", sa.String(16), nullable=False, server_default="none"),
        sa.Column("evidence_file_id", sa.BigInteger(), sa.ForeignKey("evidence_files.id"), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        _check("payer_type", ("company", "project_fund", "employee", "other"), "ck_exhibition_expense_payer"),
        _check("reimbursement_status", ("none", "pending", "reimbursed", "self_paid"), "ck_exhibition_expense_reimbursement"),
    )
    op.create_index("ix_exhibition_expenses_entity_id", "exhibition_expenses", ["entity_id"])
    op.create_index("ix_exhibition_expenses_project_id", "exhibition_expenses", ["project_id"])

    op.create_table(
        "exhibition_tasks",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("project_id", sa.BigInteger(), sa.ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("assignee_user_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("due_on", sa.Date(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="todo"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        _check("status", ("todo", "doing", "done", "blocked"), "ck_exhibition_task_status"),
    )
    op.create_index("ix_exhibition_tasks_project_id", "exhibition_tasks", ["project_id"])

    op.create_table(
        "exhibition_target_links",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("target_id", sa.BigInteger(), sa.ForeignKey("biz_classification_targets.id"), nullable=False),
        sa.Column("project_id", sa.BigInteger(), sa.ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("contract_id", sa.BigInteger(), sa.ForeignKey("exhibition_contracts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("target_id", name="uq_exhibition_target_link_target"),
    )
    op.create_index("ix_exhibition_target_links_target_id", "exhibition_target_links", ["target_id"])
    op.create_index("ix_exhibition_target_links_project_id", "exhibition_target_links", ["project_id"])

    op.create_table(
        "exhibition_invoice_links",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("project_id", sa.BigInteger(), sa.ForeignKey("exhibition_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("claim_id", sa.BigInteger(), sa.ForeignKey("biz_invoice_classifications.id"), nullable=False),
        sa.Column("contract_id", sa.BigInteger(), sa.ForeignKey("exhibition_contracts.id"), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("claim_id", name="uq_exhibition_invoice_link_claim"),
    )
    op.create_index("ix_exhibition_invoice_links_project_id", "exhibition_invoice_links", ["project_id"])
    op.create_index("ix_exhibition_invoice_links_claim_id", "exhibition_invoice_links", ["claim_id"])


def downgrade() -> None:
    op.drop_table("exhibition_invoice_links")
    op.drop_table("exhibition_target_links")
    op.drop_table("exhibition_tasks")
    op.drop_table("exhibition_expenses")
    op.drop_table("exhibition_payments")
    op.drop_table("exhibition_funding_receipts")
    op.drop_table("exhibition_fundings")
    op.drop_table("exhibition_budget_lines")
    op.drop_table("exhibition_contract_milestones")
    op.drop_table("exhibition_contracts")
    op.drop_table("exhibition_project_members")
    op.drop_table("exhibition_projects")
