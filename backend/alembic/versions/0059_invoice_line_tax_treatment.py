"""Preserve explicit invoice tax treatment without inferring it for existing rows."""
from alembic import op
import sqlalchemy as sa

revision = "0059_invoice_line_tax_treatment"
down_revision = "0058_historical_subject_snapshots"
branch_labels = depends_on = None


def upgrade():
    op.add_column("invoice_lines", sa.Column("tax_treatment", sa.String(24), nullable=True))
    op.create_check_constraint("ck_invoice_lines_tax_treatment", "invoice_lines",
        "tax_treatment IS NULL OR tax_treatment IN ('taxable','zero_rate','exempt','non_taxable')")


def downgrade():
    op.drop_constraint("ck_invoice_lines_tax_treatment", "invoice_lines", type_="check")
    op.drop_column("invoice_lines", "tax_treatment")
