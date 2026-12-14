"""Add declared source period metadata to immutable evidence file records.

Revision ID: 0036_evidence_upload_period
Revises: 0035_user_phone
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0036_evidence_upload_period"
down_revision = "0035_user_phone"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("evidence_files", sa.Column("period_ym", sa.String(length=7), nullable=True))
    op.add_column("evidence_files", sa.Column("period_start", sa.Date(), nullable=True))
    op.add_column("evidence_files", sa.Column("period_end", sa.Date(), nullable=True))
    op.create_index("ix_evidence_files_period_ym", "evidence_files", ["period_ym"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_evidence_files_period_ym", table_name="evidence_files")
    op.drop_column("evidence_files", "period_end")
    op.drop_column("evidence_files", "period_start")
    op.drop_column("evidence_files", "period_ym")
