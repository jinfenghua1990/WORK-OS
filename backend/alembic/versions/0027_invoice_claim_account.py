"""Store the selected standard account on an exhibition invoice claim link."""
from alembic import op
import sqlalchemy as sa


revision = "0027_invoice_claim_account"
down_revision = "0026_session_money"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "exhibition_invoice_links",
        sa.Column("account_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "fk_ex_invoice_link_account",
        "exhibition_invoice_links",
        "accounts",
        ["account_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_exhibition_invoice_links_account_id",
        "exhibition_invoice_links",
        ["account_id"],
    )


def downgrade():
    op.drop_index("ix_exhibition_invoice_links_account_id", table_name="exhibition_invoice_links")
    op.drop_constraint("fk_ex_invoice_link_account", "exhibition_invoice_links", type_="foreignkey")
    op.drop_column("exhibition_invoice_links", "account_id")
