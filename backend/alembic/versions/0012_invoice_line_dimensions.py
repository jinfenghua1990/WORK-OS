"""Add invoice line dimensions captured by tax exports.

Revision ID: 0012_invoice_line_dimensions
Revises: 0011_approval_types_bank_tx
Create Date: 2026-12-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0012_invoice_line_dimensions"
down_revision = "0011_approval_types_bank_tx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("invoice_lines", sa.Column("spec", sa.String(length=120), nullable=True))
    op.add_column("invoice_lines", sa.Column("unit", sa.String(length=30), nullable=True))
    op.add_column("invoice_lines", sa.Column("quantity", sa.Numeric(20, 6), nullable=True))
    op.add_column("invoice_lines", sa.Column("unit_price", sa.Numeric(20, 6), nullable=True))


def downgrade() -> None:
    op.drop_column("invoice_lines", "unit_price")
    op.drop_column("invoice_lines", "quantity")
    op.drop_column("invoice_lines", "unit")
    op.drop_column("invoice_lines", "spec")
