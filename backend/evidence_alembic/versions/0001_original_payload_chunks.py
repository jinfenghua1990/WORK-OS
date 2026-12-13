"""Immutable original row chunks, independent of business DB migration history."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "evidence_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE SCHEMA IF NOT EXISTS workos_evidence")
    op.create_table("workos_raw_payload_chunks",
        sa.Column("sha256", sa.String(64), primary_key=True),
        sa.Column("batch_id", sa.BigInteger(), nullable=False),
        sa.Column("batch_token", sa.String(64), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.CheckConstraint("length(sha256) = 64", name="raw_chunk_sha_length"),
        sa.CheckConstraint("length(batch_token) = 64", name="raw_batch_token_length"), schema="workos_evidence")
    op.create_index("ix_workos_raw_payload_chunks_batch_token", "workos_raw_payload_chunks", ["batch_token"], schema="workos_evidence")


def downgrade():
    raise RuntimeError("Original evidence schema cannot be destructively downgraded")
