"""Add service cost accounts for small enterprise accounting."""
from alembic import op
import sqlalchemy as sa

revision = "0028_meeting_service_cost"
down_revision = "0027_invoice_claim_account"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("ck_accounts_category_valid", "accounts", type_="check")
    op.create_check_constraint("ck_accounts_category_valid", "accounts", "category IN ('asset','liability','equity','cost','revenue','expense','suspense')")
    conn = op.get_bind()
    codes = ["4002", "400201", "400202", "400203", "400204", "400205", "400206", "400207"]
    existing = conn.execute(sa.text("SELECT code FROM accounts WHERE code = ANY(:codes)"), {"codes": codes}).scalars().all()
    if existing:
        raise RuntimeError("Service cost account codes already exist; review conflicts: " + ", ".join(existing))
    for code, name, parent in [
        ("4002", "劳务成本", None),
        ("400201", "劳务成本-场地费", "4002"),
        ("400202", "劳务成本-住宿费", "4002"),
        ("400203", "劳务成本-交通费", "4002"),
        ("400204", "劳务成本-讲师费", "4002"),
        ("400205", "劳务成本-搭建及布置费", "4002"),
        ("400206", "劳务成本-会务服务费", "4002"),
        ("400207", "劳务成本-其他项目支出", "4002"),
    ]:
        conn.execute(sa.text("INSERT INTO accounts (code,name,category,normal_side,parent_code,requires_party,requires_business_line,requires_project,is_system,is_active) VALUES (:code,:name,'cost','debit',:parent,false,true,true,true,true)"), {"code": code, "name": name, "parent": parent})


def downgrade():
    conn = op.get_bind()
    used = conn.execute(sa.text("SELECT count(*) FROM journal_lines j JOIN accounts a ON a.id=j.account_id WHERE a.code IN ('4002','400201','400202','400203','400204','400205','400206','400207')")).scalar_one()
    linked = conn.execute(sa.text("SELECT count(*) FROM exhibition_invoice_links l JOIN accounts a ON a.id=l.account_id WHERE a.code IN ('4002','400201','400202','400203','400204','400205','400206','400207')")).scalar_one()
    if used or linked:
        raise RuntimeError("Service cost accounts are in use and cannot be removed")
    conn.execute(sa.text("DELETE FROM accounts WHERE code IN ('4002','400201','400202','400203','400204','400205','400206','400207')"))
    op.drop_constraint("ck_accounts_category_valid", "accounts", type_="check")
    op.create_check_constraint("ck_accounts_category_valid", "accounts", "category IN ('asset','liability','equity','revenue','expense','suspense')")
