"""Track project claim release without deleting history.

Revision ID: 0013_biz_claim_release
Revises: 0012_invoice_line_dimensions
Create Date: 2026-12-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0013_biz_claim_release"
down_revision = "0012_invoice_line_dimensions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("biz_invoice_classifications", sa.Column("released_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("biz_invoice_classifications", sa.Column("released_by", sa.BigInteger(), nullable=True))
    op.add_column("biz_invoice_classifications", sa.Column("release_reason", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_biz_classifications_released_by",
        "biz_invoice_classifications",
        "users",
        ["released_by"],
        ["id"],
    )
    # A released row keeps its release reason; an active row must not look released.
    op.create_check_constraint(
        op.f("ck_biz_invoice_classifications_claim_release"),
        "biz_invoice_classifications",
        "(active = true AND released_at IS NULL) OR (active = false)",
    )
    # One invoice allocation belongs to at most one meeting: the database refuses
    # a second active claim even when two requests race past the service check.
    op.create_index(
        "uq_biz_claim_active",
        "biz_invoice_classifications",
        ["allocation_id"],
        unique=True,
        postgresql_where=sa.text("active"),
    )


def downgrade() -> None:
    op.drop_index("uq_biz_claim_active", table_name="biz_invoice_classifications")
    op.drop_constraint(op.f("ck_biz_invoice_classifications_claim_release"), "biz_invoice_classifications", type_="check")
    op.drop_constraint("fk_biz_classifications_released_by", "biz_invoice_classifications", type_="foreignkey")
    op.drop_column("biz_invoice_classifications", "release_reason")
    op.drop_column("biz_invoice_classifications", "released_by")
    op.drop_column("biz_invoice_classifications", "released_at")
