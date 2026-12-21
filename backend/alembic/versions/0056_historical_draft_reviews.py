"""Append-only decisions on historical operational drafts."""
from alembic import op
import os
import re
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0056_historical_draft_reviews"
down_revision = "0055_operational_drafts"
branch_labels = depends_on = None


def upgrade():
    op.create_table("historical_draft_reviews",
        sa.Column("id",sa.BigInteger(),sa.Identity(always=True),primary_key=True),
        sa.Column("draft_id",sa.BigInteger(),sa.ForeignKey("historical_operational_drafts.id"),nullable=False),
        sa.Column("decision",sa.String(16),nullable=False),
        sa.Column("source_hash",sa.String(64),nullable=False),
        sa.Column("evidence_ids",JSONB(),nullable=False),
        sa.Column("note",sa.Text(),nullable=False),
        sa.Column("reviewed_by",sa.BigInteger(),sa.ForeignKey("users.id"),nullable=False),
        sa.Column("reviewed_at",sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.UniqueConstraint("draft_id",name="uq_historical_draft_review"),
        sa.CheckConstraint("decision IN ('confirmed','rejected')",name="ck_hist_draft_review_decision"))
    op.execute("ALTER TABLE public.historical_draft_reviews ENABLE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON public.historical_draft_reviews FROM PUBLIC")
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON public.historical_draft_reviews FROM anon;
      END IF;
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON public.historical_draft_reviews FROM authenticated;
      END IF;
    END $$""")
    role = os.environ.get("B2B_RUNTIME_ROLE","workos_business_app")
    if role:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*",role):
            raise RuntimeError("Invalid B2B_RUNTIME_ROLE")
        if op.get_bind().execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).scalar():
            op.execute(f'GRANT SELECT, INSERT ON public.historical_draft_reviews TO "{role}"')
            op.execute(f'GRANT USAGE, SELECT ON SEQUENCE public.historical_draft_reviews_id_seq TO "{role}"')
            op.execute(f'CREATE POLICY historical_review_app ON public.historical_draft_reviews TO "{role}" USING (true) WITH CHECK (true)')


def downgrade():
    op.drop_table("historical_draft_reviews")
