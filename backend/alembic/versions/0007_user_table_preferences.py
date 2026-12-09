"""Add user_table_preferences for persisted custom table column order and visibility.

Revision ID: 0007_user_table_preferences
Revises: 0006_biz_bridge
Create Date: 2026-12-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007_user_table_preferences"
down_revision = "0006_biz_bridge"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_table_preferences",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("table_key", sa.String(length=80), nullable=False),
        sa.Column(
            "columns_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "table_key", name="uq_user_table_pref_user_key"),
    )
    op.create_index("ix_user_table_pref_user_id", "user_table_preferences", ["user_id"])


def downgrade() -> None:
    op.drop_table("user_table_preferences")
