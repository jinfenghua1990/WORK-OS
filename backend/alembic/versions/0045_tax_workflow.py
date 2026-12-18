"""Local tax workflow tables. No provider secrets or live writes."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0045_tax_workflow"
down_revision = "0044_historical_vouchers"
branch_labels = depends_on = None


def pk():
    return sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True)


def fk(name, target, nullable=False):
    return sa.Column(name, sa.BigInteger(), sa.ForeignKey(target), nullable=nullable)


def stamp(name):
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade():
    op.create_table("tax_provider_connections", pk(), fk("entity_id", "entities.id"),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("run_mode", sa.String(16), nullable=False),
        sa.Column("credential_alias", sa.String(64), nullable=False),
        sa.Column("tax_login_status", sa.String(24), nullable=False),
        fk("updated_by", "users.id", True), stamp("updated_at"),
        sa.UniqueConstraint("entity_id", "provider"),
        sa.CheckConstraint("run_mode = 'mock'", name="ck_tax_connection_mock"))
    op.create_table("tax_invoice_issue_requests", pk(), fk("entity_id", "entities.id"),
        sa.Column("idempotency_key", sa.String(128), nullable=False, unique=True),
        sa.Column("source_type", sa.String(32), nullable=False),
        sa.Column("source_id", sa.BigInteger()),
        sa.Column("buyer_name", sa.String(128), nullable=False),
        sa.Column("buyer_tax_id", sa.String(64), nullable=False),
        sa.Column("invoice_type", sa.String(32), nullable=False),
        sa.Column("lines", postgresql.JSONB(), nullable=False),
        sa.Column("total", sa.Numeric(20, 4), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        fk("created_by", "users.id"), fk("confirmed_by", "users.id", True), stamp("created_at"),
        sa.CheckConstraint("status IN ('draft','mock_completed')", name="ck_tax_request_mock_status"))
    op.create_index("ix_tax_invoice_issue_requests_entity_id", "tax_invoice_issue_requests", ["entity_id"])
    op.create_table("tax_invoice_sync_jobs", pk(), fk("entity_id", "entities.id"),
        sa.Column("period_ym", sa.String(7), nullable=False),
        sa.Column("direction", sa.String(12), nullable=False),
        sa.Column("status", sa.String(24), nullable=False), fk("triggered_by", "users.id"), stamp("created_at"))
    op.create_table("tax_invoice_verifications", pk(), fk("entity_id", "entities.id"),
        sa.Column("invoice_no", sa.String(64), nullable=False),
        sa.Column("local_duplicate", sa.Boolean(), nullable=False),
        sa.Column("verify_status", sa.String(24), nullable=False),
        fk("verified_by", "users.id"), stamp("verified_at"))


def downgrade():
    for table in ("tax_invoice_verifications", "tax_invoice_sync_jobs", "tax_invoice_issue_requests", "tax_provider_connections"):
        op.drop_table(table)
