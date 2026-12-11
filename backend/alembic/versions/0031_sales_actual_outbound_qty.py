"""Track actual ERP shipped quantity separately from ordered quantity."""

from alembic import op
import sqlalchemy as sa


revision = "0031_sales_actual_outbound_qty"
down_revision = "0030_expense_payer_splits"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "sales_order_ledger_lines",
        sa.Column("actual_outbound_qty", sa.Numeric(18, 4), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("sales_order_ledger_lines", "actual_outbound_qty")
