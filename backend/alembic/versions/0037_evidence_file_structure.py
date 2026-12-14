"""Add structural metadata for archived source files.

Revision ID: 0037_evidence_file_structure
Revises: 0036_evidence_upload_period
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0037_evidence_file_structure"
down_revision = "0036_evidence_upload_period"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("evidence_files", sa.Column("row_count", sa.BigInteger(), nullable=True))
    op.add_column("evidence_files", sa.Column("sheet_count", sa.Integer(), nullable=True))
    op.add_column("evidence_files", sa.Column("column_count", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("evidence_files", "column_count")
    op.drop_column("evidence_files", "sheet_count")
    op.drop_column("evidence_files", "row_count")
