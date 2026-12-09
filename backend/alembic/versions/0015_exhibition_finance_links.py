"""Link exhibition operations to existing finance facts; no data backfill.

Revision ID: 0015_exhibition_finance_links
Revises: 0014_exhibition_core
"""
import sqlalchemy as sa
from alembic import op

revision = "0015_exhibition_finance_links"
down_revision = "0014_exhibition_core"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "exhibition_finance_links",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("funding_id", sa.BigInteger(), sa.ForeignKey("exhibition_fundings.id")),
        sa.Column("payment_id", sa.BigInteger(), sa.ForeignKey("exhibition_payments.id")),
        sa.Column("expense_id", sa.BigInteger(), sa.ForeignKey("exhibition_expenses.id")),
        sa.Column("bank_tx_id", sa.BigInteger(), sa.ForeignKey("bank_transactions.id")),
        sa.Column("advance_item_id", sa.BigInteger(), sa.ForeignKey("personal_advance_items.id")),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True)),
        sa.Column("released_by", sa.BigInteger(), sa.ForeignKey("users.id")),
        sa.Column("release_reason", sa.Text()),
        sa.CheckConstraint(
            "(bank_tx_id IS NOT NULL AND advance_item_id IS NULL AND expense_id IS NULL "
            "AND ((funding_id IS NOT NULL AND payment_id IS NULL) OR (funding_id IS NULL AND payment_id IS NOT NULL))) "
            "OR (bank_tx_id IS NULL AND advance_item_id IS NOT NULL AND expense_id IS NOT NULL "
            "AND funding_id IS NULL AND payment_id IS NULL)", name="ck_exhibition_finance_link_target"
        ),
    )
    for key in ("bank_tx_id", "advance_item_id", "payment_id", "expense_id"):
        op.create_index("uq_ex_fin_link_active_" + key, "exhibition_finance_links", [key], unique=True,
                        postgresql_where=sa.text("released_at IS NULL AND " + key + " IS NOT NULL"))
    op.create_index("ix_ex_fin_link_funding", "exhibition_finance_links", ["funding_id"])


def downgrade():
    # Do not silently discard financial reconciliation history.
    if op.get_bind().execute(sa.text("SELECT 1 FROM exhibition_finance_links LIMIT 1")).first():
        raise RuntimeError("存在财务关联历史；禁止直接降级丢弃，请使用经确认的备份恢复流程")
    op.drop_table("exhibition_finance_links")
