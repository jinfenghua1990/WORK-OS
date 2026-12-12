"""Allow a distinct reimbursement per recorded employee share."""
from alembic import op
import sqlalchemy as sa

revision = "0034_advance_split"
down_revision = "0033_employee_binding"


def upgrade():
    op.add_column("personal_advance_items", sa.Column("expense_split_id", sa.BigInteger(),
        sa.ForeignKey("exhibition_expense_payer_splits.id", ondelete="SET NULL"), nullable=True))
    op.drop_index("uq_personal_advance_active_invoice", table_name="personal_advance_items")
    op.execute("""CREATE UNIQUE INDEX uq_personal_advance_active_invoice
        ON personal_advance_items (invoice_id) WHERE is_active_binding AND expense_split_id IS NULL""")
    op.execute("""CREATE UNIQUE INDEX uq_personal_advance_active_split
        ON personal_advance_items (expense_split_id) WHERE is_active_binding AND expense_split_id IS NOT NULL""")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM personal_advance_items WHERE expense_split_id IS NOT NULL)")):
        raise RuntimeError("存在按份额报销的历史记录，不能直接降级")
    op.drop_index("uq_personal_advance_active_split", table_name="personal_advance_items")
    op.drop_index("uq_personal_advance_active_invoice", table_name="personal_advance_items")
    op.drop_column("personal_advance_items", "expense_split_id")
    op.execute("""CREATE UNIQUE INDEX uq_personal_advance_active_invoice
        ON personal_advance_items (invoice_id) WHERE is_active_binding""")
