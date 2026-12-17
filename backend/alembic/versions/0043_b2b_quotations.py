"""Add B2B quotation snapshots."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
import os

revision = "0043_b2b_quotations"
down_revision = "0042_cost_reprice_indexes"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "coffee_b2b_quotations",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("customer_id", sa.BigInteger(), sa.ForeignKey("parties.id"), nullable=False),
        sa.Column("quote_no", sa.String(48), nullable=False, unique=True),
        sa.Column("quote_date", sa.Date(), nullable=False),
        sa.Column("valid_days", sa.Integer(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("sales_order_id", sa.BigInteger(), sa.ForeignKey("sales_order_ledger.id"), unique=True),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_coffee_b2b_quotations_entity_id", "coffee_b2b_quotations", ["entity_id"])
    role = os.environ.get("B2B_RUNTIME_ROLE")
    if role:
        bind = op.get_bind()
        quoted = bind.dialect.identifier_preparer.quote_identifier(role)
        bind.exec_driver_sql(f"GRANT SELECT, INSERT, UPDATE ON coffee_b2b_quotations TO {quoted}")


def downgrade():
    op.drop_index("ix_coffee_b2b_quotations_entity_id", table_name="coffee_b2b_quotations")
    op.drop_table("coffee_b2b_quotations")
