"""Store review-only operational drafts linked to historical vouchers."""
from alembic import op
import os
import re
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0055_operational_drafts"
down_revision = "0054_historical_workflow_lines"
branch_labels = depends_on = None


def upgrade():
    op.create_table("historical_operational_drafts",
        sa.Column("id",sa.BigInteger(),sa.Identity(always=True),primary_key=True),
        sa.Column("entity_id",sa.BigInteger(),sa.ForeignKey("entities.id"),nullable=False),
        sa.Column("voucher_id",sa.BigInteger(),sa.ForeignKey("historical_vouchers.id"),nullable=False),
        sa.Column("category",sa.String(48),nullable=False),
        sa.Column("source_hash",sa.String(64),nullable=False),
        sa.Column("payload",JSONB(),nullable=False),
        sa.Column("status",sa.String(24),nullable=False),
        sa.Column("created_by",sa.BigInteger(),sa.ForeignKey("users.id"),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.UniqueConstraint("voucher_id","category",name="uq_hist_operational_voucher_category"),
        sa.CheckConstraint("status = 'pending'",name="ck_hist_operational_pending"))
    op.execute("ALTER TABLE public.historical_operational_drafts ENABLE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON public.historical_operational_drafts FROM PUBLIC")
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON public.historical_operational_drafts FROM anon;
      END IF;
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON public.historical_operational_drafts FROM authenticated;
      END IF;
    END $$""")
    role = os.environ.get("B2B_RUNTIME_ROLE","workos_business_app")
    if role:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*",role):
            raise RuntimeError("Invalid B2B_RUNTIME_ROLE")
        if op.get_bind().execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).scalar():
            op.execute(f'GRANT SELECT, INSERT ON public.historical_operational_drafts TO "{role}"')
            op.execute(f'GRANT USAGE, SELECT ON SEQUENCE public.historical_operational_drafts_id_seq TO "{role}"')
            op.execute(f'CREATE POLICY historical_operational_app ON public.historical_operational_drafts TO "{role}" USING (true) WITH CHECK (true)')


def downgrade():
    op.drop_table("historical_operational_drafts")
