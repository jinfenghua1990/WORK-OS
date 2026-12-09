"""Business ownership bridge; append-only allocation histories."""
from alembic import op
revision = "0006_biz_bridge"
down_revision = "0005_stage3_l3_treasury"
branch_labels = None
depends_on = None

from sqlalchemy import Table, Column, BigInteger, String, ForeignKey, Boolean, Numeric, Text, Integer, DateTime, Identity, UniqueConstraint, func
from sqlalchemy import MetaData

m = MetaData()
# Minimal FK target declarations for compiling DDL only; never create these tables.
for table in ('users','entities','business_lines','invoices'):
    Table(table, m, Column('id', BigInteger, primary_key=True))
scope = Table("biz_line_memberships", m,
    Column("user_id", BigInteger, ForeignKey("users.id"), primary_key=True),
    Column("entity_id", BigInteger, ForeignKey("entities.id"), primary_key=True),
    Column("business_line_id", BigInteger, ForeignKey("business_lines.id"), primary_key=True),
    Column("can_classify", Boolean, nullable=False, server_default="false"))
targets = Table("biz_classification_targets", m,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("entity_id", BigInteger, ForeignKey("entities.id"), nullable=False),
    Column("business_line_id", BigInteger, ForeignKey("business_lines.id"), nullable=False),
    Column("code", String(64), nullable=False),
    Column("name", String(200), nullable=False),
    Column("kind", String(24), nullable=False),
    Column("active", Boolean, nullable=False, server_default="true"),
    UniqueConstraint("entity_id","business_line_id","code",name="uq_biz_targets_scope_code"))
alloc = Table("biz_invoice_allocations", m,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("invoice_id", BigInteger, ForeignKey("invoices.id"), nullable=False, index=True),
    Column("business_line_id", BigInteger, ForeignKey("business_lines.id"), nullable=False),
    Column("net", Numeric(20,4), nullable=False),
    Column("tax", Numeric(20,4), nullable=False),
    Column("active", Boolean, nullable=False, server_default="true"),
    Column("reason", Text, nullable=False),
    Column("created_by", BigInteger, ForeignKey("users.id"), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()))
classify = Table("biz_invoice_classifications", m,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("allocation_id", BigInteger, ForeignKey("biz_invoice_allocations.id"), nullable=False, index=True),
    Column("target_id", BigInteger, ForeignKey("biz_classification_targets.id"), nullable=False),
    Column("net", Numeric(20,4), nullable=False),
    Column("tax", Numeric(20,4), nullable=False),
    Column("active", Boolean, nullable=False, server_default="true"),
    Column("reason", Text, nullable=False),
    Column("created_by", BigInteger, ForeignKey("users.id"), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()))
revisions = Table("biz_invoice_revisions", m,
    Column("invoice_id", BigInteger, ForeignKey("invoices.id"), primary_key=True),
    Column("version", Integer, nullable=False))

def upgrade():
    for table in (scope, targets, alloc, classify, revisions):
        table.create(op.get_bind())

def downgrade():
    raise RuntimeError("禁止自动删除发票归属历史；请使用已验证的本地备份恢复")
