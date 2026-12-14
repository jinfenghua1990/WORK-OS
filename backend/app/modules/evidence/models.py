from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class EvidenceFile(Base):
    """Immutable original evidence file metadata with global SHA-256 deduplication."""

    __tablename__ = "evidence_files"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=True, index=True)
    sha256: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    storage_backend: Mapped[str] = mapped_column(String(16), nullable=False)
    object_key: Mapped[str] = mapped_column(String(255), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), default="application/octet-stream", nullable=False)
    byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    file_category: Mapped[str] = mapped_column(String(40), default="general", nullable=False, index=True)
    period_code: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    period_source: Mapped[str | None] = mapped_column(String(24), nullable=True)
    period_start: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    period_rows: Mapped[int | None] = mapped_column(Integer, nullable=True)
    uploaded_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class EvidenceLink(Base):
    """Polymorphic link binding business/finance records to immutable original evidence."""

    __tablename__ = "evidence_links"
    __table_args__ = (
        UniqueConstraint("evidence_file_id", "target_type", "target_id", "relation_role", name="uq_evidence_link_target"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    evidence_file_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("evidence_files.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    target_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    relation_role: Mapped[str] = mapped_column(String(32), default="primary", nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ImportMappingTemplate(Base):
    __tablename__ = "import_mapping_templates"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    code: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    batch_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    column_mapping: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ImportBatch(Base):
    """Six-stage human-confirmed import pipeline batch state machine."""

    __tablename__ = "import_batches"
    __table_args__ = (
        CheckConstraint(
            "status IN ('uploaded', 'mapped', 'validated', 'confirmed', 'posted', 'dedup_archived', 'rejected')",
            name="import_batch_status_valid",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    batch_code: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    entity_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("entities.id"), nullable=True, index=True)
    batch_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    evidence_file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("evidence_files.id"), nullable=False)
    template_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("import_mapping_templates.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="uploaded", nullable=False, index=True)
    total_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    valid_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    posted_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ImportRawRow(Base):
    """Immutable raw parsed rows (JSONB) preserved permanently for full traceability."""

    __tablename__ = "import_raw_rows"
    __table_args__ = (UniqueConstraint("batch_id", "row_number", name="uq_import_raw_row_num"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    batch_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("import_batches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    raw_archive_ref: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ImportStagedRow(Base):
    """Mapped and validated staging rows awaiting explicit human confirmation."""

    __tablename__ = "import_staged_rows"
    __table_args__ = (
        UniqueConstraint("batch_id", "row_number", name="uq_import_staged_row_num"),
        CheckConstraint(
            "validation_status IN ('pending', 'valid', 'warning', 'error')",
            name="staged_row_status_valid",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    batch_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("import_batches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    raw_row_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("import_raw_rows.id", ondelete="CASCADE"), nullable=False)
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    source_system: Mapped[str] = mapped_column(String(40), default="manual", nullable=False)
    source_key: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    normalized_data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    validation_status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    validation_messages: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    user_acknowledged: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
