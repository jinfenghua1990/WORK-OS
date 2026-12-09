"""Rename the business master display label without changing any identifiers.

Revision ID: 0017_conference_labels
Revises: 0016_exhibition_cost_claims
"""
from alembic import op
import sqlalchemy as sa

revision = "0017_conference_labels"
down_revision = "0016_exhibition_cost_claims"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(sa.text("UPDATE business_lines SET name='会务项目' WHERE code='exhibition' AND name='展会项目'"))
    op.execute(sa.text("""UPDATE biz_classification_targets t SET name='会务团队公共费用'
        FROM exhibition_cost_targets c WHERE c.target_id=t.id AND c.kind='team'
        AND t.name='展会团队公共费用'"""))
    op.execute(sa.text("""UPDATE biz_classification_targets t SET name='会务个人 · ' || substring(t.name from 8)
        FROM exhibition_cost_targets c WHERE c.target_id=t.id AND c.kind='personal'
        AND t.name LIKE '展会个人 · %'"""))


def downgrade():
    op.execute(sa.text("UPDATE business_lines SET name='展会项目' WHERE code='exhibition' AND name='会务项目'"))
    op.execute(sa.text("""UPDATE biz_classification_targets t SET name='展会团队公共费用'
        FROM exhibition_cost_targets c WHERE c.target_id=t.id AND c.kind='team'
        AND t.name='会务团队公共费用'"""))
    op.execute(sa.text("""UPDATE biz_classification_targets t SET name='展会个人 · ' || substring(t.name from 8)
        FROM exhibition_cost_targets c WHERE c.target_id=t.id AND c.kind='personal'
        AND t.name LIKE '会务个人 · %'"""))
