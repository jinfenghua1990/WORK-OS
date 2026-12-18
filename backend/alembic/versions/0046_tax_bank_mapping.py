"""Local bank account mappings for read-only cloud reconciliation."""
from alembic import op
import sqlalchemy as sa

revision = "0046_tax_bank_mapping"
down_revision = "0045_tax_workflow"
branch_labels = depends_on = None


def upgrade():
    op.create_table("tax_bank_account_mappings",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("book_key", sa.String(64), nullable=False),
        sa.Column("cloud_account_id", sa.String(64), nullable=False),
        sa.Column("bank_account_id", sa.BigInteger(), sa.ForeignKey("bank_accounts.id"), nullable=False),
        sa.Column("updated_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("entity_id", "book_key", "cloud_account_id", name="uq_tax_bank_cloud"),
        sa.UniqueConstraint("entity_id", "book_key", "bank_account_id", name="uq_tax_bank_local"))


def downgrade():
    op.drop_table("tax_bank_account_mappings")
