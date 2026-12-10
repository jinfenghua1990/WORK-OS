"""Complete conference terminology in seeded display names; preserve IDs and accounting.
No historical documents, custom names or accounting classification are changed.
"""
from alembic import op
import sqlalchemy as sa

revision = "0021_conference_display_names"
down_revision = "0020_funding_payouts"
branch_labels = None
depends_on = None


def upgrade():
    # 0017 already handled the normal upgrade; also cover legacy default labels.
    op.execute(sa.text("UPDATE business_lines SET name='会务项目' WHERE code='exhibition' AND name IN ('展会项目','展会')"))
    op.execute(sa.text("""UPDATE biz_classification_targets t SET name='会务团队公共费用'
        FROM exhibition_cost_targets c WHERE c.target_id=t.id AND c.kind='team'
        AND t.name='展会团队公共费用'"""))
    op.execute(sa.text("""UPDATE biz_classification_targets t SET name='会务个人 · ' || substring(t.name from 8)
        FROM exhibition_cost_targets c WHERE c.target_id=t.id AND c.kind='personal'
        AND t.name LIKE '展会个人 · %'"""))
    op.execute(sa.text("""UPDATE roles SET description='咖啡采销、盘点与会务项目单据录入与导入'
        WHERE code='ops_clerk' AND description='咖啡采销、盘点与展会项目单据录入与导入'"""))
    # Rename only exact original system labels; the specimen/in-transit and expense
    # scope, account code, category, auxiliary dimensions and balances stay intact.
    op.execute(sa.text("""UPDATE accounts SET name='发出商品（样品与在途）'
        WHERE is_system IS TRUE AND code='1406' AND name='发出商品（展会样品与在途）'"""))
    op.execute(sa.text("""UPDATE accounts SET name='销售费用-会务及样品费'
        WHERE is_system IS TRUE AND code='660102' AND name='销售费用-展会及样品费'"""))


def downgrade():
    # Keep current names rather than reintroducing obsolete labels into a live system.
    # Schema is unchanged and custom/historical data must not be overwritten.
    pass
