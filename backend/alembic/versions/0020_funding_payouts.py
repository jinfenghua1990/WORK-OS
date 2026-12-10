"""Cooperation settlement plans, referenced through existing finance links."""
from alembic import op
import sqlalchemy as sa

revision = "0020_funding_payouts"
down_revision = "0019_expense_references"
branch_labels = None
depends_on = None

OLD = (
    "(bank_tx_id IS NOT NULL AND advance_item_id IS NULL AND expense_id IS NULL "
    "AND ((funding_id IS NOT NULL AND payment_id IS NULL) OR (funding_id IS NULL AND payment_id IS NOT NULL))) "
    "OR (bank_tx_id IS NULL AND advance_item_id IS NOT NULL AND expense_id IS NOT NULL AND funding_id IS NULL AND payment_id IS NULL) "
    "OR (bank_tx_id IS NOT NULL AND advance_item_id IS NULL AND expense_id IS NOT NULL AND funding_id IS NULL AND payment_id IS NULL)"
)
NEW = "(payout_id IS NULL AND (" + OLD + ")) OR (payout_id IS NOT NULL AND bank_tx_id IS NOT NULL AND advance_item_id IS NULL AND funding_id IS NULL AND payment_id IS NULL AND expense_id IS NULL)"

def upgrade():
    op.create_unique_constraint("uq_ex_funding_project_id","exhibition_fundings",["project_id","id"])
    op.create_table("exhibition_funding_payouts",
        sa.Column("id",sa.BigInteger(),sa.Identity(always=True),primary_key=True),
        sa.Column("funding_id",sa.BigInteger(),nullable=False),
        sa.ForeignKeyConstraint(["project_id","funding_id"],["exhibition_fundings.project_id","exhibition_fundings.id"],name="fk_ex_payout_funding_project"),
        sa.Column("project_id",sa.BigInteger(),sa.ForeignKey("exhibition_projects.id"),nullable=False),
        sa.Column("kind",sa.String(24),nullable=False),
        sa.Column("amount",sa.Numeric(20,4),nullable=False),
        sa.Column("planned_on",sa.Date(),nullable=False),
        sa.Column("reason",sa.Text(),nullable=False),
        sa.Column("created_by",sa.BigInteger(),sa.ForeignKey("users.id"),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.Column("cancelled_at",sa.DateTime(timezone=True)),
        sa.Column("cancelled_by",sa.BigInteger(),sa.ForeignKey("users.id")),
        sa.Column("cancel_reason",sa.Text()),
        sa.CheckConstraint("kind IN ('principal_return','profit_distribution')",name="ck_ex_payout_kind"),
        sa.CheckConstraint("amount > 0",name="ck_ex_payout_positive"),
        sa.CheckConstraint("(cancelled_at IS NULL AND cancelled_by IS NULL AND cancel_reason IS NULL) OR (cancelled_at IS NOT NULL AND cancelled_by IS NOT NULL AND cancel_reason IS NOT NULL)",name="ck_ex_payout_cancel"))
    for key in ("funding_id","project_id"):
        op.create_index("ix_exhibition_funding_payouts_"+key,"exhibition_funding_payouts",[key])
    op.add_column("exhibition_finance_links",sa.Column("payout_id",sa.BigInteger(),nullable=True))
    op.create_foreign_key("fk_ex_fin_payout","exhibition_finance_links","exhibition_funding_payouts",["payout_id"],["id"])
    op.create_index("uq_ex_fin_link_active_payout_id","exhibition_finance_links",["payout_id"],unique=True,
        postgresql_where=sa.text("released_at IS NULL AND payout_id IS NOT NULL"))
    op.drop_constraint("ck_exhibition_finance_link_target","exhibition_finance_links",type_="check")
    op.create_check_constraint("ck_exhibition_finance_link_target","exhibition_finance_links",NEW)

def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM exhibition_funding_payouts LIMIT 1")).first():
        raise RuntimeError("已有合作资金结算历史，禁止直接降级丢弃")
    op.drop_constraint("ck_exhibition_finance_link_target","exhibition_finance_links",type_="check")
    op.create_check_constraint("ck_exhibition_finance_link_target","exhibition_finance_links",OLD)
    op.drop_index("uq_ex_fin_link_active_payout_id",table_name="exhibition_finance_links")
    op.drop_constraint("fk_ex_fin_payout","exhibition_finance_links",type_="foreignkey")
    op.drop_column("exhibition_finance_links","payout_id")
    op.drop_table("exhibition_funding_payouts")
    op.drop_constraint("uq_ex_funding_project_id","exhibition_fundings",type_="unique")
