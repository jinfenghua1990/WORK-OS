"""Link an employee party to an explicitly confirmed account."""
from alembic import op
import sqlalchemy as sa

revision = "0033_employee_binding"
down_revision = "0032_coffee_purchase_receipts"


def upgrade():
    op.add_column("parties", sa.Column("employee_user_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True))
    op.execute("CREATE UNIQUE INDEX uq_employee_per_entity ON parties (coalesce(entity_id, 0), employee_user_id) WHERE employee_user_id IS NOT NULL")


def downgrade():
    op.drop_index("uq_employee_per_entity", table_name="parties")
    op.drop_column("parties", "employee_user_id")
