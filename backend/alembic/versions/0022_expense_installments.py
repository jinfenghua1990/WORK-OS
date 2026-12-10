"""Allow multiple whole bank payments and reuse of existing project payments."""
from alembic import op
import sqlalchemy as sa

revision="0022_expense_installments"
down_revision="0021_conference_display_names"
branch_labels=None
depends_on=None

def upgrade():
    op.create_table("exhibition_expense_payment_refs",
        sa.Column("expense_id",sa.BigInteger(),nullable=False),
        sa.Column("payment_id",sa.BigInteger(),nullable=False),
        sa.Column("project_id",sa.BigInteger(),nullable=False),
        sa.PrimaryKeyConstraint("expense_id","payment_id"),
        sa.UniqueConstraint("payment_id",name="uq_ex_expense_payment_ref"),
        sa.ForeignKeyConstraint(["project_id","expense_id"],["exhibition_expenses.project_id","exhibition_expenses.id"],name="fk_ex_exp_pay_expense"),
        sa.ForeignKeyConstraint(["project_id","payment_id"],["exhibition_payments.project_id","exhibition_payments.id"],name="fk_ex_exp_pay_payment"))
    # Only copy existing reference IDs into the additive relation; no business amount changes.
    op.execute(sa.text("""INSERT INTO exhibition_expense_payment_refs (expense_id,payment_id,project_id)
        SELECT id,payment_id,project_id FROM exhibition_expenses WHERE payment_id IS NOT NULL"""))
    op.drop_index("uq_ex_fin_link_active_expense_id",table_name="exhibition_finance_links")
    # An employee expense still has exactly one reimbursement detail. Bank payments can be multiple.
    op.create_index("uq_ex_fin_link_active_expense_advance","exhibition_finance_links",["expense_id"],unique=True,
        postgresql_where=sa.text("released_at IS NULL AND expense_id IS NOT NULL AND advance_item_id IS NOT NULL"))
    op.create_index("ix_ex_fin_link_expense","exhibition_finance_links",["expense_id"])

def downgrade():
    c=op.get_bind()
    if c.execute(sa.text("""SELECT 1 FROM exhibition_expense_payment_refs r JOIN exhibition_expenses e ON e.id=r.expense_id
            WHERE e.payment_id IS DISTINCT FROM r.payment_id
        UNION ALL SELECT 1 FROM exhibition_finance_links WHERE expense_id IS NOT NULL AND released_at IS NULL
            GROUP BY expense_id HAVING count(*)>1
        UNION ALL SELECT 1 FROM exhibition_expense_payment_refs r JOIN exhibition_finance_links l
            ON l.expense_id=r.expense_id AND l.released_at IS NULL LIMIT 1""")).first():
        raise RuntimeError("已有分次付款引用，禁止降级丢失关联")
    op.drop_index("ix_ex_fin_link_expense",table_name="exhibition_finance_links")
    op.drop_index("uq_ex_fin_link_active_expense_advance",table_name="exhibition_finance_links")
    op.create_index("uq_ex_fin_link_active_expense_id","exhibition_finance_links",["expense_id"],unique=True,
        postgresql_where=sa.text("released_at IS NULL AND expense_id IS NOT NULL"))
    op.drop_table("exhibition_expense_payment_refs")
