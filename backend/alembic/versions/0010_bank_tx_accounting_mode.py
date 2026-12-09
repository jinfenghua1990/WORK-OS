"""Bank transaction accounting mode, counter bank account and multi-account allocations.

Revision ID: 0010_bank_tx_accounting_mode
Revises: 0009_stage5_l4_coffee_sales
Create Date: 2026-12-09

Design notes:
- ``accounting_mode`` is NULL for legacy rows claimed before this revision; new claims always set it.
- ``bank_tx_allocations`` carries one row per accounting line of a bank transaction. A single-account
  claim writes exactly one row; a split claim writes N rows whose amounts must sum to the original
  transaction amount (enforced in the service layer, never silently rounded).
- ``claim_status`` gains ``claimed_direct`` and ``claimed_transfer`` so that direct-account and
  internal-transfer claims no longer masquerade as subledger settlements or 1999 suspense.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_bank_tx_accounting_mode"
down_revision = "0009_stage5_l4_coffee_sales"
branch_labels = None
depends_on = None

_NEW_CLAIM_STATUSES = (
    "'unclaimed', 'pending_approval', 'claimed_subledger', 'claimed_suspense', "
    "'claimed_direct', 'claimed_transfer', 'ignored'"
)
_OLD_CLAIM_STATUSES = (
    "'unclaimed', 'pending_approval', 'claimed_subledger', 'claimed_suspense', 'ignored'"
)


def upgrade() -> None:
    # 1. accounting_mode + counter bank account on bank_transactions
    op.add_column("bank_transactions", sa.Column("accounting_mode", sa.String(length=24), nullable=True))
    op.add_column(
        "bank_transactions",
        sa.Column("counter_bank_account_id", sa.BigInteger(), sa.ForeignKey("bank_accounts.id"), nullable=True),
    )
    op.create_check_constraint(
        "ck_bank_tx_accounting_mode_valid",
        "bank_transactions",
        "accounting_mode IS NULL OR accounting_mode IN "
        "('subledger', 'direct', 'internal_transfer', 'suspense')",
    )
    op.create_index("ix_bank_transactions_accounting_mode", "bank_transactions", ["accounting_mode"])

    # 2. extend claim_status domain
    op.drop_constraint("ck_bank_tx_claim_status_valid", "bank_transactions", type_="check")
    op.create_check_constraint(
        "ck_bank_tx_claim_status_valid",
        "bank_transactions",
        f"claim_status IN ({_NEW_CLAIM_STATUSES})",
    )

    # 3. per-line accounting allocations
    op.create_table(
        "bank_tx_allocations",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column(
            "bank_tx_id",
            sa.BigInteger(),
            sa.ForeignKey("bank_transactions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.BigInteger(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("amount", sa.Numeric(precision=20, scale=4), nullable=False),
        sa.Column("business_line_id", sa.BigInteger(), sa.ForeignKey("business_lines.id"), nullable=True),
        sa.Column("project_id", sa.BigInteger(), nullable=True),
        sa.Column("party_id", sa.BigInteger(), sa.ForeignKey("parties.id"), nullable=True),
        sa.Column("memo", sa.Text(), nullable=False, server_default=""),
        sa.Column("journal_entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("bank_tx_id", "line_no", name="uq_bank_tx_allocations_tx_line"),
        sa.CheckConstraint("amount > 0", name="ck_bank_tx_allocations_amount_positive"),
        sa.CheckConstraint("line_no >= 1", name="ck_bank_tx_allocations_line_no_positive"),
    )
    op.create_index("ix_bank_tx_allocations_tx_id", "bank_tx_allocations", ["bank_tx_id"])
    op.create_index("ix_bank_tx_allocations_account_id", "bank_tx_allocations", ["account_id"])


def downgrade() -> None:
    op.drop_index("ix_bank_tx_allocations_account_id", table_name="bank_tx_allocations")
    op.drop_index("ix_bank_tx_allocations_tx_id", table_name="bank_tx_allocations")
    op.drop_table("bank_tx_allocations")

    op.drop_constraint("ck_bank_tx_claim_status_valid", "bank_transactions", type_="check")
    op.create_check_constraint(
        "ck_bank_tx_claim_status_valid",
        "bank_transactions",
        f"claim_status IN ({_OLD_CLAIM_STATUSES})",
    )
    # Rows claimed as direct/transfer cannot be represented in the old domain; park them as ignored
    # so the downgrade never fails on live data. This is a lossy but safe fallback.
    op.execute(
        "UPDATE bank_transactions SET claim_status = 'ignored' "
        "WHERE claim_status IN ('claimed_direct', 'claimed_transfer')"
    )

    op.drop_index("ix_bank_transactions_accounting_mode", table_name="bank_transactions")
    op.drop_constraint("ck_bank_tx_accounting_mode_valid", "bank_transactions", type_="check")
    op.drop_column("bank_transactions", "counter_bank_account_id")
    op.drop_column("bank_transactions", "accounting_mode")
