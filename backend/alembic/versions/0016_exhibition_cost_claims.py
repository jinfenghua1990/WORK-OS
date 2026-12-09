"""Team and personal destinations for the one shared invoice pool.

Revision ID: 0016_exhibition_cost_claims
Revises: 0015_exhibition_finance_links
"""
import sqlalchemy as sa
from alembic import op

revision = "0016_exhibition_cost_claims"
down_revision = "0015_exhibition_finance_links"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("exhibition_cost_targets",
        sa.Column("target_id",sa.BigInteger(),sa.ForeignKey("biz_classification_targets.id"),primary_key=True),
        sa.Column("entity_id",sa.BigInteger(),sa.ForeignKey("entities.id"),nullable=False),
        sa.Column("business_line_id",sa.BigInteger(),sa.ForeignKey("business_lines.id"),nullable=False),
        sa.Column("kind",sa.String(16),nullable=False),
        sa.Column("person_user_id",sa.BigInteger(),sa.ForeignKey("users.id"),nullable=True),
        sa.CheckConstraint("(kind='team' AND person_user_id IS NULL) OR (kind='personal' AND person_user_id IS NOT NULL)",name="ck_ex_cost_target_kind"))
    op.create_index("uq_ex_cost_team","exhibition_cost_targets",["entity_id","business_line_id"],unique=True,postgresql_where=sa.text("kind='team'"))
    op.create_index("uq_ex_cost_person","exhibition_cost_targets",["entity_id","business_line_id","person_user_id"],unique=True,postgresql_where=sa.text("kind='personal'"))
    op.create_table("exhibition_cost_claims",
        sa.Column("claim_id",sa.BigInteger(),sa.ForeignKey("biz_invoice_classifications.id"),primary_key=True),
        sa.Column("purpose",sa.String(300),nullable=False),
        sa.Column("payer_type",sa.String(16),nullable=False),
        sa.Column("payer_user_id",sa.BigInteger(),sa.ForeignKey("users.id"),nullable=True),
        sa.Column("reimbursement_intent",sa.String(16),nullable=False),
        sa.CheckConstraint("payer_type IN ('company','project_fund','employee','other')",name="ck_ex_cost_claim_payer"),
        sa.CheckConstraint("(payer_type='employee' AND payer_user_id IS NOT NULL AND reimbursement_intent IN ('pending','self_paid')) OR (payer_type<>'employee' AND payer_user_id IS NULL AND reimbursement_intent='none')",name="ck_ex_cost_claim_intent"))


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM exhibition_cost_targets LIMIT 1")).first():
        raise RuntimeError("存在展会团队/个人领取历史，禁止降级丢弃")
    op.drop_table("exhibition_cost_claims")
    op.drop_table("exhibition_cost_targets")
