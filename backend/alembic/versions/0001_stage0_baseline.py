"""stage0 baseline system_meta

Revision ID: 0001_stage0_baseline
Revises:
Create Date: 2026-12-08
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001_stage0_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "system_meta",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("schema_epoch", sa.String(length=32), nullable=False),
        sa.Column("app_version", sa.String(length=32), nullable=False),
        sa.Column("base_currency", sa.String(length=3), nullable=False),
        sa.Column("opening_date", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_system_meta_singleton"),
    )
    op.execute(
        """
        INSERT INTO system_meta (id, schema_epoch, app_version, base_currency)
        VALUES (1, 'workos-v2', '2.0.0-stage0', 'CNY')
        """
    )


def downgrade() -> None:
    op.drop_table("system_meta")
