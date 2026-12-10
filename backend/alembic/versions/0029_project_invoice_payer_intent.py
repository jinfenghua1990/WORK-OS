"""Record payer and reimbursement intent on project invoice claims."""
from alembic import op
import sqlalchemy as sa


revision = "0029_project_invoice_payer"
down_revision = "0028_meeting_service_cost"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("exhibition_invoice_links", sa.Column("payer_type", sa.String(16), nullable=False, server_default="company"))
    op.add_column("exhibition_invoice_links", sa.Column("payer_user_id", sa.BigInteger(), nullable=True))
    op.add_column("exhibition_invoice_links", sa.Column("reimbursement_intent", sa.String(16), nullable=False, server_default="none"))
    op.alter_column("exhibition_invoice_links", "payer_type", server_default=None)
    op.alter_column("exhibition_invoice_links", "reimbursement_intent", server_default=None)
    op.create_foreign_key("fk_ex_invoice_link_payer_user", "exhibition_invoice_links", "users", ["payer_user_id"], ["id"])
    op.create_check_constraint("ck_ex_invoice_link_payer_type", "exhibition_invoice_links",
        "payer_type IN ('company','project_fund','employee','other')")
    op.create_check_constraint("ck_ex_invoice_link_reimbursement_intent", "exhibition_invoice_links",
        "reimbursement_intent IN ('none','pending','self_paid')")
    op.create_check_constraint("ck_ex_invoice_link_payer_intent", "exhibition_invoice_links",
        "(payer_type = 'employee' AND payer_user_id IS NOT NULL AND reimbursement_intent IN ('pending','self_paid')) "
        "OR (payer_type <> 'employee' AND payer_user_id IS NULL AND reimbursement_intent = 'none')")


def downgrade():
    op.drop_constraint("ck_ex_invoice_link_payer_intent", "exhibition_invoice_links", type_="check")
    op.drop_constraint("ck_ex_invoice_link_reimbursement_intent", "exhibition_invoice_links", type_="check")
    op.drop_constraint("ck_ex_invoice_link_payer_type", "exhibition_invoice_links", type_="check")
    op.drop_constraint("fk_ex_invoice_link_payer_user", "exhibition_invoice_links", type_="foreignkey")
    op.drop_column("exhibition_invoice_links", "reimbursement_intent")
    op.drop_column("exhibition_invoice_links", "payer_user_id")
    op.drop_column("exhibition_invoice_links", "payer_type")
