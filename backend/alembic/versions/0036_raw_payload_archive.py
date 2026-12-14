"""Store immutable parsed-row archives separately without changing row IDs.

Revision ID: 0038_raw_payload_archive
Revises: 0036_evidence_period
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0038_raw_payload_archive"
down_revision = "0036_evidence_period"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("import_raw_rows", sa.Column("raw_archive_ref", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    # Dropping references would destroy traceability. Refuse until all payloads
    # have been verified and restored inline by the operator.
    bind = op.get_bind()
    if bind.scalar(sa.text("SELECT count(*) FROM import_raw_rows WHERE raw_archive_ref IS NOT NULL")):
        raise RuntimeError("Archived raw rows must be restored inline before downgrade")
    op.drop_column("import_raw_rows", "raw_archive_ref")
