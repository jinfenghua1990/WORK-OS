from sqlalchemy import Table, Column, BigInteger, String, ForeignKey, Boolean, Numeric, Text, Integer, DateTime, Identity, UniqueConstraint, func
from app.core.database import Base

m = Base.metadata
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
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("released_at", DateTime(timezone=True), nullable=True),
    Column("released_by", BigInteger, ForeignKey("users.id"), nullable=True),
    Column("release_reason", Text, nullable=True))
revisions = Table("biz_invoice_revisions", m,
    Column("invoice_id", BigInteger, ForeignKey("invoices.id"), primary_key=True),
    Column("version", Integer, nullable=False))
