from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Numeric, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class TaxConnection(Base):
    __tablename__ = "tax_provider_connections"
    __table_args__ = (UniqueConstraint("entity_id", "provider"), CheckConstraint("run_mode = 'mock'", name="ck_tax_connection_mock"))
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id"))
    provider: Mapped[str] = mapped_column(String(32), default="ningmengyun")
    run_mode: Mapped[str] = mapped_column(String(16), default="mock")
    credential_alias: Mapped[str] = mapped_column(String(64), default="")
    tax_login_status: Mapped[str] = mapped_column(String(24), default="disconnected")
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TaxIssueRequest(Base):
    __tablename__ = "tax_invoice_issue_requests"
    __table_args__ = (CheckConstraint("status IN ('draft','mock_completed')", name="ck_tax_request_mock_status"),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id"), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    source_type: Mapped[str] = mapped_column(String(32))
    source_id: Mapped[int | None] = mapped_column(BigInteger)
    buyer_name: Mapped[str] = mapped_column(String(128))
    buyer_tax_id: Mapped[str] = mapped_column(String(64))
    invoice_type: Mapped[str] = mapped_column(String(32))
    lines: Mapped[list] = mapped_column(JSONB)
    total: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    status: Mapped[str] = mapped_column(String(24), default="draft")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    confirmed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TaxSyncJob(Base):
    __tablename__ = "tax_invoice_sync_jobs"
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id"))
    period_ym: Mapped[str] = mapped_column(String(7))
    direction: Mapped[str] = mapped_column(String(12))
    status: Mapped[str] = mapped_column(String(24), default="mock_completed")
    triggered_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TaxVerification(Base):
    __tablename__ = "tax_invoice_verifications"
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id"))
    invoice_no: Mapped[str] = mapped_column(String(64))
    local_duplicate: Mapped[bool] = mapped_column(Boolean)
    verify_status: Mapped[str] = mapped_column(String(24), default="not_verified")
    verified_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TaxBankAccountMapping(Base):
    __tablename__ = "tax_bank_account_mappings"
    __table_args__ = (
        UniqueConstraint("entity_id", "book_key", "cloud_account_id", name="uq_tax_bank_cloud"),
        UniqueConstraint("entity_id", "book_key", "bank_account_id", name="uq_tax_bank_local"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id"))
    book_key: Mapped[str] = mapped_column(String(64))
    cloud_account_id: Mapped[str] = mapped_column(String(64))
    bank_account_id: Mapped[int] = mapped_column(ForeignKey("bank_accounts.id"))
    updated_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class TaxSubjectMapping(Base):
    __tablename__ = "tax_subject_mappings"
    __table_args__ = (
        UniqueConstraint("entity_id", "book_key", "cloud_code", name="uq_tax_subject_cloud"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id"))
    book_key: Mapped[str] = mapped_column(String(64))
    cloud_code: Mapped[str] = mapped_column(String(64))
    cloud_name: Mapped[str] = mapped_column(String(255))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    updated_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class CloudInvoiceItem(Base):
    """Locally persisted snapshot of an invoice item supplied by an authorized client."""
    __tablename__ = "cloud_invoice_items"
    __table_args__ = (UniqueConstraint("entity_id", "source_key", name="uq_cloud_invoice_item_source"),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id"), nullable=False, index=True)
    source_key: Mapped[str] = mapped_column(String(200), nullable=False)
    item_name: Mapped[str] = mapped_column(String(200), nullable=False)
    default_rate: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    tax_classification_code: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    tax_classification_short_name: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    spec: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    unit: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    usage: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="authorized_client", nullable=False)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
