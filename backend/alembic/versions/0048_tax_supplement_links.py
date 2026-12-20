from alembic import op
import sqlalchemy as sa
revision = "0048_tax_supplement_links"
down_revision = "0047_tax_subject_mapping"
branch_labels = depends_on = None

def upgrade():
    op.create_table("tax_supplement_links",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("invoice_id", sa.BigInteger(), sa.ForeignKey("invoices.id"), nullable=False),
        sa.Column("cohort_id", sa.BigInteger(), sa.ForeignKey("tax_unbilled_cohorts.id"), nullable=False),
        sa.Column("reconciliation_period_id", sa.BigInteger(), sa.ForeignKey("tax_reconciliation_periods.id"), nullable=False),
        sa.Column("sales_order_id", sa.BigInteger(), sa.ForeignKey("sales_order_ledger.id"), nullable=True),
        sa.Column("sales_reference", sa.String(128), nullable=False),
        sa.Column("amount", sa.Numeric(20,4), nullable=False),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("invoice_id","cohort_id","sales_reference",name="uq_tax_supplement_link"),
        sa.CheckConstraint("amount > 0",name="ck_tax_supplement_positive"))
    op.create_index("ix_tax_supplement_invoice", "tax_supplement_links", ["invoice_id"])
    op.create_index("ix_tax_supplement_cohort", "tax_supplement_links", ["cohort_id"])

    op.execute("ALTER TABLE tax_supplement_links ENABLE ROW LEVEL SECURITY")
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='workos_business_app') THEN
        GRANT SELECT, INSERT ON tax_supplement_links TO workos_business_app;
        GRANT USAGE, SELECT ON SEQUENCE tax_supplement_links_id_seq TO workos_business_app;
        CREATE POLICY workos_supplement_read ON tax_supplement_links FOR SELECT TO workos_business_app USING (true);
        CREATE POLICY workos_supplement_insert ON tax_supplement_links FOR INSERT TO workos_business_app WITH CHECK (true);
      END IF;
    END $$""")

def downgrade():
    raise RuntimeError("Supplement links are audit records; automatic removal is disabled")
