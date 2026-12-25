"""Persist checksummed LemonCloud historical subject snapshots in DB for cloud access."""
import os
import re
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0058_historical_subject_snapshots"
down_revision = "0057_invoice_accounting_account"
branch_labels = depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("historical_subject_snapshots"):
        op.create_table(
            "historical_subject_snapshots",
            sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
            sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False, unique=True),
            sa.Column("account_name", sa.String(200), nullable=False),
            sa.Column("payload", JSONB(), nullable=False),
            sa.Column("source_sha256", sa.String(64), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
    op.execute("ALTER TABLE public.historical_subject_snapshots ENABLE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON public.historical_subject_snapshots FROM PUBLIC")
    op.execute(
        """DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
            REVOKE ALL ON public.historical_subject_snapshots FROM anon;
          END IF;
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
            REVOKE ALL ON public.historical_subject_snapshots FROM authenticated;
          END IF;
        END $$"""
    )
    role = os.environ.get("B2B_RUNTIME_ROLE", "workos_business_app")
    if role:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", role):
            raise RuntimeError("Invalid B2B_RUNTIME_ROLE")
        if op.get_bind().execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).scalar():
            op.execute(f'GRANT SELECT, INSERT, UPDATE ON public.historical_subject_snapshots TO "{role}"')
            op.execute(f'GRANT USAGE, SELECT ON SEQUENCE public.historical_subject_snapshots_id_seq TO "{role}"')
            op.execute("DROP POLICY IF EXISTS historical_subject_snapshots_app ON public.historical_subject_snapshots")
            op.execute(
                f'CREATE POLICY historical_subject_snapshots_app ON public.historical_subject_snapshots TO "{role}" USING (true) WITH CHECK (true)'
            )


def downgrade() -> None:
    op.drop_table("historical_subject_snapshots")
