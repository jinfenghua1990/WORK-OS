"""Persist historical workflow annotations without duplicating ledger amounts."""
from alembic import op
import os
import re
import sqlalchemy as sa

revision = "0054_historical_workflow_lines"
down_revision = "0053_historical_auxiliary"
branch_labels = depends_on = None


def upgrade():
    op.create_table("historical_workflow_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("voucher_id", sa.BigInteger(), sa.ForeignKey("historical_vouchers.id"), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(48), nullable=False),
        sa.Column("source_hash", sa.String(64), nullable=False),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("voucher_id", "line_no", name="uq_historical_workflow_line"),
        sa.CheckConstraint("line_no >= 1", name="ck_historical_workflow_line_no"))
    op.execute("ALTER TABLE public.historical_workflow_lines ENABLE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON public.historical_workflow_lines FROM PUBLIC")
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON public.historical_workflow_lines FROM anon;
      END IF;
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON public.historical_workflow_lines FROM authenticated;
      END IF;
    END $$""")
    role = os.environ.get("B2B_RUNTIME_ROLE", "workos_business_app")
    if role:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", role):
            raise RuntimeError("Invalid B2B_RUNTIME_ROLE")
        if op.get_bind().execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).scalar():
            op.execute(f'GRANT SELECT, INSERT ON public.historical_workflow_lines TO "{role}"')
            op.execute(f'GRANT USAGE, SELECT ON SEQUENCE public.historical_workflow_lines_id_seq TO "{role}"')
            op.execute(f'CREATE POLICY historical_workflow_app ON public.historical_workflow_lines TO "{role}" USING (true) WITH CHECK (true)')


def downgrade():
    op.drop_table("historical_workflow_lines")
