"""Historical auxiliary accounting reference snapshot."""
from alembic import op
import os
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0053_historical_auxiliary"
down_revision = "0052_lemon_trial_history"
branch_labels = depends_on = None


def upgrade():
    op.create_table("historical_auxiliary_snapshots",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False, unique=True),
        sa.Column("subjects", JSONB(), nullable=False),
        sa.Column("masters", JSONB(), nullable=False),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    op.execute("ALTER TABLE public.historical_auxiliary_snapshots ENABLE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON public.historical_auxiliary_snapshots FROM PUBLIC")
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON public.historical_auxiliary_snapshots FROM anon;
      END IF;
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON public.historical_auxiliary_snapshots FROM authenticated;
      END IF;
    END $$""")
    role = os.environ.get("B2B_RUNTIME_ROLE", "workos_business_app")
    if role:
        import re
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", role):
            raise RuntimeError("Invalid B2B_RUNTIME_ROLE")
        if op.get_bind().execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).scalar():
            op.execute(f'GRANT SELECT, INSERT ON public.historical_auxiliary_snapshots TO "{role}"')
            op.execute(f'GRANT USAGE, SELECT ON SEQUENCE public.historical_auxiliary_snapshots_id_seq TO "{role}"')
            op.execute(f'CREATE POLICY historical_auxiliary_app ON public.historical_auxiliary_snapshots TO "{role}" USING (true) WITH CHECK (true)')


def downgrade():
    op.drop_table("historical_auxiliary_snapshots")
