"""Expense references: one claim, existing or direct payment, optional contract."""
from alembic import op
import sqlalchemy as sa

revision = "0019_expense_references"
down_revision = "0018_conference_contract_hierarchy"
branch_labels = None
depends_on = None

OLD_CHECK = (
    "(bank_tx_id IS NOT NULL AND advance_item_id IS NULL AND expense_id IS NULL "
    "AND ((funding_id IS NOT NULL AND payment_id IS NULL) OR (funding_id IS NULL AND payment_id IS NOT NULL))) "
    "OR (bank_tx_id IS NULL AND advance_item_id IS NOT NULL AND expense_id IS NOT NULL "
    "AND funding_id IS NULL AND payment_id IS NULL)"
)
DIRECT = " OR (bank_tx_id IS NOT NULL AND advance_item_id IS NULL AND expense_id IS NOT NULL AND funding_id IS NULL AND payment_id IS NULL)"

def upgrade():
    op.create_unique_constraint("uq_ex_payment_project_id", "exhibition_payments", ["project_id","id"])
    op.add_column("exhibition_expenses", sa.Column("contract_id",sa.BigInteger(),nullable=True))
    op.add_column("exhibition_expenses", sa.Column("payment_id",sa.BigInteger(),nullable=True))
    op.create_unique_constraint("uq_ex_expense_payment","exhibition_expenses",["payment_id"])
    op.create_foreign_key("fk_ex_expense_contract_project","exhibition_expenses","exhibition_contracts",
        ["project_id","contract_id"],["project_id","id"],ondelete="RESTRICT")
    op.create_foreign_key("fk_ex_expense_payment_project","exhibition_expenses","exhibition_payments",
        ["project_id","payment_id"],["project_id","id"],ondelete="RESTRICT")
    op.create_check_constraint("ck_ex_expense_reference_scope","exhibition_expenses",
        "project_id IS NOT NULL OR (contract_id IS NULL AND payment_id IS NULL)")
    op.alter_column("exhibition_invoice_links","project_id",nullable=True)
    op.create_check_constraint("ck_ex_invoice_link_team_scope","exhibition_invoice_links",
        "project_id IS NOT NULL OR (expense_id IS NOT NULL AND contract_id IS NULL)")
    # Do not rewrite any legacy multi-invoice expense. New links enforce one active invoice
    # under an expense row lock; legacy conflicts remain visible for human correction.
    op.drop_constraint("ck_exhibition_finance_link_target","exhibition_finance_links",type_="check")
    op.create_check_constraint("ck_exhibition_finance_link_target","exhibition_finance_links",OLD_CHECK+DIRECT)

def downgrade():
    conn=op.get_bind()
    if conn.execute(sa.text("""SELECT 1 FROM exhibition_expenses WHERE contract_id IS NOT NULL OR payment_id IS NOT NULL
        UNION ALL SELECT 1 FROM exhibition_invoice_links WHERE project_id IS NULL
        UNION ALL SELECT 1 FROM exhibition_finance_links WHERE expense_id IS NOT NULL AND bank_tx_id IS NOT NULL LIMIT 1""")).first():
        raise RuntimeError("存在新增支出关联，禁止降级丢失业务引用")
    op.drop_constraint("ck_exhibition_finance_link_target","exhibition_finance_links",type_="check")
    op.create_check_constraint("ck_exhibition_finance_link_target","exhibition_finance_links",OLD_CHECK)
    op.drop_constraint("ck_ex_invoice_link_team_scope","exhibition_invoice_links",type_="check")
    op.alter_column("exhibition_invoice_links","project_id",nullable=False)
    op.drop_constraint("ck_ex_expense_reference_scope","exhibition_expenses",type_="check")
    op.drop_constraint("fk_ex_expense_payment_project","exhibition_expenses",type_="foreignkey")
    op.drop_constraint("fk_ex_expense_contract_project","exhibition_expenses",type_="foreignkey")
    op.drop_constraint("uq_ex_expense_payment","exhibition_expenses",type_="unique")
    op.drop_column("exhibition_expenses","payment_id")
    op.drop_column("exhibition_expenses","contract_id")
    op.drop_constraint("uq_ex_payment_project_id","exhibition_payments",type_="unique")
