"""Store source-backed historical invoice categories without posting journals."""
from alembic import op
import sqlalchemy as sa
import os
from sqlalchemy.dialects import postgresql

revision = "0051_lemon_invoice_categories"
down_revision = "0050_small_enterprise_vat_fx"
branch_labels = depends_on = None


def upgrade():
    # The same additive schema may already have been provisioned through Supabase.
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("historical_invoice_categories"):
        columns = {c["name"] for c in inspector.get_columns("historical_invoice_categories")}
        if not {"invoice_id", "category", "source_voucher", "source_sha256", "source_object_key",
                "evidence_file_id", "created_by"} <= columns:
            raise RuntimeError("Existing historical category table has an unexpected schema")
        return
    op.create_table("historical_invoice_categories",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("invoice_id", sa.BigInteger(), sa.ForeignKey("invoices.id"), nullable=False, unique=True),
        sa.Column("category", sa.String(120), nullable=False),
        sa.Column("source_voucher", sa.String(200), nullable=False),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("source_object_key", sa.String(200), nullable=False),
        sa.Column("evidence_file_id", sa.BigInteger(), sa.ForeignKey("evidence_files.id"), nullable=True),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    op.execute("ALTER TABLE public.historical_invoice_categories ENABLE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON public.historical_invoice_categories FROM PUBLIC")
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON public.historical_invoice_categories FROM anon;
      END IF;
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON public.historical_invoice_categories FROM authenticated;
      END IF;
    END $$""")
    role = os.environ.get("B2B_RUNTIME_ROLE", "workos_business_app")
    if role:
        bind = op.get_bind()
        role_exists = bind.execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).scalar()
        if role_exists:
            quoted = bind.dialect.identifier_preparer.quote_identifier(role)
            bind.exec_driver_sql(f"GRANT SELECT, INSERT ON historical_invoice_categories TO {quoted}")
            bind.exec_driver_sql(f"DROP POLICY IF EXISTS historical_categories_app ON historical_invoice_categories")
            bind.exec_driver_sql(f"CREATE POLICY historical_categories_app ON historical_invoice_categories TO {quoted} USING (true) WITH CHECK (true)")


def downgrade():
    op.drop_table("historical_invoice_categories")
