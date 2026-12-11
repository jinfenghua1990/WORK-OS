"""Support one expense/invoice paid by multiple company and employee shares."""
from alembic import op
import sqlalchemy as sa

revision = "0030_expense_payer_splits"
down_revision = "0029_project_invoice_payer"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("ck_exhibition_expense_payer", "exhibition_expenses", type_="check")
    op.create_check_constraint("ck_exhibition_expense_payer", "exhibition_expenses",
        "payer_type IN ('company','project_fund','employee','other','mixed')")
    op.create_check_constraint("ck_exhibition_expense_mixed_payer", "exhibition_expenses",
        "payer_type <> 'mixed' OR (payer_user_id IS NULL AND reimbursement_status = 'none')")

    op.drop_constraint("ck_ex_invoice_link_payer_type", "exhibition_invoice_links", type_="check")
    op.create_check_constraint("ck_ex_invoice_link_payer_type", "exhibition_invoice_links",
        "payer_type IN ('company','project_fund','employee','other','mixed')")

    op.create_table("exhibition_expense_payer_splits",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("expense_id", sa.BigInteger(), nullable=False),
        sa.Column("payer_type", sa.String(16), nullable=False),
        sa.Column("payer_user_id", sa.BigInteger(), nullable=True),
        sa.Column("amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("reimbursement_intent", sa.String(16), server_default="none", nullable=False),
        sa.Column("note", sa.Text(), server_default="", nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("expense_id", "id", name="uq_ex_expense_split_expense_id"),
        sa.ForeignKeyConstraint(["expense_id"], ["exhibition_expenses.id"], ondelete="CASCADE", name="fk_ex_expense_split_expense"),
        sa.ForeignKeyConstraint(["payer_user_id"], ["users.id"], name="fk_ex_expense_split_payer_user"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name="fk_ex_expense_split_created_by"),
        sa.CheckConstraint("payer_type IN ('company','project_fund','employee','other')", name="ck_ex_expense_split_payer"),
        sa.CheckConstraint("amount > 0", name="ck_ex_expense_split_positive"),
        sa.CheckConstraint("reimbursement_intent IN ('none','pending','self_paid')", name="ck_ex_expense_split_intent"),
        sa.CheckConstraint(
            "(payer_type = 'employee' AND payer_user_id IS NOT NULL AND reimbursement_intent IN ('pending','self_paid')) "
            "OR (payer_type <> 'employee' AND payer_user_id IS NULL AND reimbursement_intent = 'none')",
            name="ck_ex_expense_split_payer_intent"),
    )
    op.create_index("ix_exhibition_expense_payer_splits_expense_id", "exhibition_expense_payer_splits", ["expense_id"])

    op.add_column("exhibition_finance_links", sa.Column("expense_split_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_ex_fin_link_expense_split", "exhibition_finance_links", "exhibition_expense_payer_splits",
        ["expense_id", "expense_split_id"], ["expense_id", "id"])
    op.create_check_constraint("ck_ex_fin_link_split_scope", "exhibition_finance_links",
        "expense_split_id IS NULL OR (expense_id IS NOT NULL AND payout_id IS NULL AND funding_id IS NULL AND payment_id IS NULL)")
    op.drop_index("uq_ex_fin_link_active_expense_advance", table_name="exhibition_finance_links")
    op.create_index("uq_ex_fin_link_active_expense_advance", "exhibition_finance_links", ["expense_id"], unique=True,
        postgresql_where=sa.text("released_at IS NULL AND expense_id IS NOT NULL AND expense_split_id IS NULL AND advance_item_id IS NOT NULL"))
    op.create_index("uq_ex_fin_link_active_split_advance", "exhibition_finance_links", ["expense_split_id"], unique=True,
        postgresql_where=sa.text("released_at IS NULL AND expense_split_id IS NOT NULL AND advance_item_id IS NOT NULL"))


def downgrade():
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM exhibition_expense_payer_splits LIMIT 1")).first():
        raise RuntimeError("Expense payer splits exist; refusing to discard mixed-payment allocations")
    op.drop_index("uq_ex_fin_link_active_split_advance", table_name="exhibition_finance_links")
    op.drop_index("uq_ex_fin_link_active_expense_advance", table_name="exhibition_finance_links")
    op.create_index("uq_ex_fin_link_active_expense_advance", "exhibition_finance_links", ["expense_id"], unique=True,
        postgresql_where=sa.text("released_at IS NULL AND expense_id IS NOT NULL AND advance_item_id IS NOT NULL"))
    op.drop_constraint("ck_ex_fin_link_split_scope", "exhibition_finance_links", type_="check")
    op.drop_constraint("fk_ex_fin_link_expense_split", "exhibition_finance_links", type_="foreignkey")
    op.drop_column("exhibition_finance_links", "expense_split_id")
    op.drop_index("ix_exhibition_expense_payer_splits_expense_id", table_name="exhibition_expense_payer_splits")
    op.drop_table("exhibition_expense_payer_splits")
    op.drop_constraint("ck_ex_invoice_link_payer_type", "exhibition_invoice_links", type_="check")
    op.create_check_constraint("ck_ex_invoice_link_payer_type", "exhibition_invoice_links",
        "payer_type IN ('company','project_fund','employee','other')")
    op.drop_constraint("ck_exhibition_expense_mixed_payer", "exhibition_expenses", type_="check")
    op.drop_constraint("ck_exhibition_expense_payer", "exhibition_expenses", type_="check")
    op.create_check_constraint("ck_exhibition_expense_payer", "exhibition_expenses",
        "payer_type IN ('company','project_fund','employee','other')")
