"""Add a separate historical voucher register, without changing posted journals."""
import os
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0044_historical_vouchers"
down_revision = "0043_b2b_quotations"
branch_labels = depends_on = None


def upgrade():
    op.create_table("historical_vouchers",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("source_key", sa.String(200), nullable=False),
        sa.Column("period_ym", sa.String(7), nullable=False),
        sa.Column("voucher_date", sa.Date(), nullable=False),
        sa.Column("voucher_no", sa.String(80), nullable=False),
        sa.Column("debit", sa.Numeric(20, 4), nullable=False),
        sa.Column("credit", sa.Numeric(20, 4), nullable=False),
        sa.Column("lines", postgresql.JSONB(), nullable=False),
        sa.Column("source_header", postgresql.JSONB(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("evidence_file_id", sa.BigInteger(), sa.ForeignKey("evidence_files.id"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("entity_id", "source_key", name="uq_historical_voucher_source"))
    op.create_index("ix_historical_vouchers_entity_id", "historical_vouchers", ["entity_id"])
    op.create_index("ix_historical_vouchers_period_ym", "historical_vouchers", ["period_ym"])
    role = os.environ.get("B2B_RUNTIME_ROLE")
    if role:
        bind = op.get_bind()
        quoted = bind.dialect.identifier_preparer.quote_identifier(role)
        bind.exec_driver_sql(f"GRANT SELECT, INSERT ON historical_vouchers TO {quoted}")


def downgrade():
    op.drop_table("historical_vouchers")
