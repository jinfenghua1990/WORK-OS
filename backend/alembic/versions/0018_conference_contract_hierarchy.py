"""One upstream income contract and project-level invoice targets.
Revision ID: 0018_conference_contract_hierarchy
Revises: 0017_conference_labels
"""
from __future__ import annotations
import sqlalchemy as sa
from alembic import op
revision = "0018_conference_contract_hierarchy"
down_revision = "0017_conference_labels"
branch_labels = None
depends_on = None

def upgrade() -> None:
    # This published revision ID exceeds Alembic's default VARCHAR(32).
    # Widen metadata only, without changing revision identity or business data.
    op.execute(sa.text("ALTER TABLE alembic_version ALTER COLUMN version_num TYPE VARCHAR(128)"))
    op.add_column("exhibition_contracts", sa.Column("contract_role", sa.String(24), nullable=False, server_default="expense"))
    op.add_column("exhibition_contracts", sa.Column("parent_contract_id", sa.BigInteger(), nullable=True))
    op.execute(sa.text("""
        WITH ranked AS (
            SELECT id, project_id,
                   row_number() OVER (PARTITION BY project_id ORDER BY id) AS rn,
                   first_value(id) OVER (PARTITION BY project_id ORDER BY id) AS main_id
            FROM exhibition_contracts WHERE direction = 'income'
        )
        UPDATE exhibition_contracts AS c
        SET contract_role = CASE WHEN ranked.rn = 1 THEN 'income_main' ELSE 'income_amendment' END,
            parent_contract_id = CASE WHEN ranked.rn = 1 THEN NULL ELSE ranked.main_id END
        FROM ranked WHERE c.id = ranked.id
    """))
    op.alter_column("exhibition_contracts", "contract_role", server_default=None)
    op.create_unique_constraint("uq_exhibition_contract_project_id_id", "exhibition_contracts", ["project_id", "id"])
    op.create_foreign_key("fk_exhibition_contract_parent_same_project", "exhibition_contracts", "exhibition_contracts",
        ["project_id", "parent_contract_id"], ["project_id", "id"], ondelete="RESTRICT")
    op.create_check_constraint("ck_exhibition_contract_role", "exhibition_contracts",
        "contract_role IN ('income_main', 'income_amendment', 'expense')")
    op.create_check_constraint("ck_exhibition_contract_role_direction_parent", "exhibition_contracts",
        "(contract_role='expense' AND direction='expense' AND parent_contract_id IS NULL) OR "
        "(contract_role='income_main' AND direction='income' AND parent_contract_id IS NULL) OR "
        "(contract_role='income_amendment' AND direction='income' AND parent_contract_id IS NOT NULL)")
    op.create_index("uq_exhibition_income_main_per_project", "exhibition_contracts", ["project_id"], unique=True,
        postgresql_where=sa.text("contract_role='income_main'"))
    op.create_unique_constraint("uq_exhibition_expense_project_id_id", "exhibition_expenses", ["project_id", "id"])
    op.add_column("exhibition_invoice_links", sa.Column("expense_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_exhibition_invoice_link_expense", "exhibition_invoice_links",
        "exhibition_expenses", ["expense_id"], ["id"])
    op.create_foreign_key("fk_exhibition_invoice_link_contract_same_project", "exhibition_invoice_links",
        "exhibition_contracts", ["project_id", "contract_id"], ["project_id", "id"], ondelete="RESTRICT")
    op.create_foreign_key("fk_exhibition_invoice_link_expense_same_project", "exhibition_invoice_links",
        "exhibition_expenses", ["project_id", "expense_id"], ["project_id", "id"], ondelete="RESTRICT")
    op.create_check_constraint("ck_exhibition_invoice_link_one_target", "exhibition_invoice_links",
        "contract_id IS NULL OR expense_id IS NULL")

def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM exhibition_contracts WHERE contract_role='income_amendment' LIMIT 1")).first():
        raise RuntimeError("存在收入补充协议，禁止降级丢弃主合同关系")
    if bind.execute(sa.text("SELECT 1 FROM exhibition_invoice_links WHERE expense_id IS NOT NULL LIMIT 1")).first():
        raise RuntimeError("存在费用事项发票关联，禁止降级丢弃关联")
    op.drop_constraint("ck_exhibition_invoice_link_one_target", "exhibition_invoice_links", type_="check")
    op.drop_constraint("fk_exhibition_invoice_link_expense_same_project", "exhibition_invoice_links", type_="foreignkey")
    op.drop_constraint("fk_exhibition_invoice_link_contract_same_project", "exhibition_invoice_links", type_="foreignkey")
    op.drop_constraint("fk_exhibition_invoice_link_expense", "exhibition_invoice_links", type_="foreignkey")
    op.drop_column("exhibition_invoice_links", "expense_id")
    op.drop_constraint("uq_exhibition_expense_project_id_id", "exhibition_expenses", type_="unique")
    op.drop_index("uq_exhibition_income_main_per_project", table_name="exhibition_contracts")
    op.drop_constraint("ck_exhibition_contract_role_direction_parent", "exhibition_contracts", type_="check")
    op.drop_constraint("ck_exhibition_contract_role", "exhibition_contracts", type_="check")
    op.drop_constraint("fk_exhibition_contract_parent_same_project", "exhibition_contracts", type_="foreignkey")
    op.drop_constraint("uq_exhibition_contract_project_id_id", "exhibition_contracts", type_="unique")
    op.drop_column("exhibition_contracts", "parent_contract_id")
    op.drop_column("exhibition_contracts", "contract_role")

