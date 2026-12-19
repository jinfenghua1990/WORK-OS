"""Explicit, local cloud-to-ledger subject mappings."""
from alembic import op
import sqlalchemy as sa

revision = "0047_tax_subject_mapping"
down_revision = "0046_tax_bank_mapping"
branch_labels = depends_on = None


def upgrade():
    op.create_table("tax_subject_mappings",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("book_key", sa.String(64), nullable=False),
        sa.Column("cloud_code", sa.String(64), nullable=False),
        sa.Column("cloud_name", sa.String(255), nullable=False),
        sa.Column("account_id", sa.BigInteger(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("updated_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("entity_id", "book_key", "cloud_code", name="uq_tax_subject_cloud"))


def downgrade():
    op.drop_table("tax_subject_mappings")
