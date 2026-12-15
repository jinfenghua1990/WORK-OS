from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class EvidenceProcessingInfo(BaseModel):
    batch_id: int
    batch_code: str
    batch_type: str
    status: str
    total_rows: int
    effective_new_rows: int
    dedup_skipped_rows: int
    non_dedup_warning_rows: int
    error_rows: int
    cross_year_warning: str | None = None
    outcome_note: str | None = None


class EvidenceFileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    entity_id: int | None
    sha256: str
    storage_backend: str
    object_key: str
    original_filename: str
    content_type: str
    byte_size: int
    file_category: str
    uploaded_by: int
    verified_at: datetime | None
    created_at: datetime
    processing: EvidenceProcessingInfo | None = None
    period_code: str | None = None
    period_source: str | None = None
    period_start: date | None = None
    period_end: date | None = None
    period_rows: int | None = None
    storage_exists: bool | None = None


class EvidenceUploadResponse(BaseModel):
    archive_parse_error: str | None = None
    file: EvidenceFileOut
    deduplicated: bool
    auto_processed_batch: ImportBatchOut | None = None


class EvidenceProcessRequest(BaseModel):
    batch_type: str | None = Field(default=None, max_length=40)
    source_system: str | None = Field(default=None, max_length=40)


class EvidenceLinkCreateRequest(BaseModel):
    evidence_file_id: int
    target_type: str = Field(min_length=2, max_length=64)
    target_id: str = Field(min_length=1, max_length=64)
    relation_role: str = Field(default="primary", max_length=32)


class EvidenceLinkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    evidence_file_id: int
    target_type: str
    target_id: str
    relation_role: str
    created_by: int
    created_at: datetime


class ImportTemplateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    code: str
    name: str
    batch_type: str
    column_mapping: dict[str, Any]


class ImportRawRowOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    row_number: int
    raw_data: dict[str, Any]


class ImportStagedRowOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    raw_row_id: int
    row_number: int
    source_system: str
    source_key: str | None
    normalized_data: dict[str, Any]
    validation_status: str
    validation_messages: list[str]
    user_acknowledged: bool


class ImportBatchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    batch_code: str
    entity_id: int | None
    batch_type: str
    evidence_file_id: int
    template_id: int | None
    status: str
    total_rows: int
    valid_rows: int
    error_rows: int
    summary_json: dict[str, Any]
    created_by: int
    confirmed_by: int | None
    confirmed_at: datetime | None
    posted_by: int | None
    posted_at: datetime | None
    rejected_reason: str | None
    created_at: datetime
    updated_at: datetime


class ImportBatchDetailOut(BaseModel):
    batch: ImportBatchOut
    evidence_file: EvidenceFileOut
    raw_rows: list[ImportRawRowOut]
    staged_rows: list[ImportStagedRowOut]


class ImportMapRequest(BaseModel):
    template_id: int | None = None
    column_mapping: dict[str, str] | None = None
    source_system: str = Field(default="manual", max_length=40)


class ImportAcknowledgeRequest(BaseModel):
    acknowledged: bool = True


class ImportConfirmRequest(BaseModel):
    note: str | None = Field(default=None, max_length=255)


class ImportConfirmAndPostRequest(BaseModel):
    note: str | None = Field(default=None, max_length=255)
    acknowledge_warnings: bool = False


class ImportRejectRequest(BaseModel):
    reason: str = Field(min_length=2, max_length=500)


EvidenceUploadResponse.model_rebuild()
