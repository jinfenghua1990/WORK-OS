"""Historical voucher register. Imported records never post to the live ledger."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel, Field, TypeAdapter, ValidationError, field_validator
from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, Identity, Numeric, String, UniqueConstraint, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.core.config import get_settings
from app.core.database import Base, get_db
from app.core.deployment_targets import raw_archive_ready
from app.core.errors import AppError
from app.core.storage import StorageBackend
from app.modules.evidence import service as evidence
from app.modules.evidence.router import get_storage, read_evidence_upload
from app.modules.foundation.deps import CurrentUser, require_roles
from app.modules.foundation.models import Entity
from app.modules.foundation.service import write_audit_log

router = APIRouter(prefix="/api/v1/ledger/historical", tags=["historical-ledger"])
READ = ("owner", "finance_approver", "finance_clerk", "auditor", "viewer")
WRITE = ("owner", "finance_approver")


class HistoricalVoucher(Base):
    __tablename__ = "historical_vouchers"
    __table_args__ = (UniqueConstraint("entity_id", "source_key", name="uq_historical_voucher_source"),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id"), index=True)
    source_key: Mapped[str] = mapped_column(String(200))
    period_ym: Mapped[str] = mapped_column(String(7), index=True)
    voucher_date: Mapped[date] = mapped_column(Date)
    voucher_no: Mapped[str] = mapped_column(String(80))
    debit: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    credit: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    lines: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    source_header: Mapped[dict[str, Any]] = mapped_column(JSONB)
    content_hash: Mapped[str] = mapped_column(String(64))
    evidence_file_id: Mapped[int] = mapped_column(ForeignKey("evidence_files.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SourceLine(BaseModel):
    subject_code: str = Field(min_length=1, max_length=64)
    subject_name: str = ""
    memo: str = ""
    currency: str
    debit: Decimal
    credit: Decimal
    source: dict[str, Any] = Field(default_factory=dict)

    @field_validator("debit", "credit")
    @classmethod
    def finite_amount(cls, value: Decimal) -> Decimal:
        if not value.is_finite() or abs(value) >= Decimal("10000000000000000") or value.as_tuple().exponent < -4:
            raise ValueError("金额超出精度范围")
        return value


class SourceVoucher(BaseModel):
    source_account: str
    source_key: str = Field(min_length=1, max_length=200)
    period: str
    date: date
    voucher_word: str = ""
    voucher_number: str = ""
    lines: list[SourceLine] = Field(min_length=2, max_length=1000)
    source_header: dict[str, Any] = Field(default_factory=dict)


def validate_rows(data: bytes, entity_name: str) -> list[SourceVoucher]:
    try:
        rows = TypeAdapter(list[SourceVoucher]).validate_json(data)
    except (ValidationError, ValueError) as exc:
        raise AppError("HISTORICAL_FORMAT", "历史凭证文件格式错误", status_code=422) from exc
    if not rows or len(rows) > 10000:
        raise AppError("HISTORICAL_SIZE", "每批须包含 1 至 10000 张凭证", status_code=422)
    keys = set()
    for row in rows:
        if row.source_account != entity_name or not row.source_key.startswith(f"lemon_acc:{entity_name}:"):
            raise AppError("HISTORICAL_ENTITY", "源账套与所选主体不一致", status_code=409)
        if row.source_key in keys or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", row.period):
            raise AppError("HISTORICAL_KEY", "凭证来源键重复或期间无效", status_code=422)
        keys.add(row.source_key)
        if any(line.currency != "RMB" and line.currency != "CNY" for line in row.lines):
            raise AppError("HISTORICAL_CURRENCY", "当前历史台账仅支持人民币", status_code=422)
        if sum(x.debit for x in row.lines) != sum(x.credit for x in row.lines):
            raise AppError("HISTORICAL_BALANCE", "存在借贷不平的历史凭证", status_code=422)
    return rows


def fingerprint(row: SourceVoucher) -> str:
    data = json.dumps(row.model_dump(mode="json"), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


@router.get("")
def list_historical(entity_id: int, period: str | None = None, offset: int = Query(0, ge=0),
                    limit: int = Query(50, ge=1, le=200), _: CurrentUser = Depends(require_roles(*READ)),
                    db: Session = Depends(get_db)):
    filters = [HistoricalVoucher.entity_id == entity_id]
    if period:
        filters.append(HistoricalVoucher.period_ym == period)
    total = db.scalar(select(func.count()).select_from(HistoricalVoucher).where(*filters)) or 0
    rows = db.scalars(select(HistoricalVoucher).where(*filters).order_by(
        HistoricalVoucher.voucher_date.desc(), HistoricalVoucher.id.desc()).offset(offset).limit(limit)).all()
    return {"total": total, "rows": [{"id": r.id, "period": r.period_ym, "date": r.voucher_date,
        "voucher_no": r.voucher_no, "debit": str(r.debit), "credit": str(r.credit), "lines": r.lines,
        "source_key": r.source_key, "evidence_file_id": r.evidence_file_id} for r in rows]}


@router.post("/import")
async def import_historical(entity_id: int = Form(...), file: UploadFile = File(...),
        actor: CurrentUser = Depends(require_roles(*WRITE)), db: Session = Depends(get_db),
        storage: StorageBackend = Depends(get_storage)):
    if storage.backend_name != "r2" or not raw_archive_ready(get_settings()):
        raise AppError("HISTORICAL_ARCHIVE_REQUIRED", "需启用 R2 和原始凭证归档后才能导入", status_code=409)
    entity = db.get(Entity, entity_id)
    if not entity or not entity.is_active:
        raise AppError("ENTITY_NOT_FOUND", "经营主体不存在或已停用", status_code=404)
    if not (file.filename or "").lower().endswith(".json"):
        raise AppError("HISTORICAL_FORMAT", "请选择历史凭证 JSON 文件", status_code=422)
    data = await read_evidence_upload(file)
    rows = validate_rows(data, entity.name)
    # Serialize imports for the same entity; conflicting source records are never overwritten.
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"historical:{entity_id}", 0))))
    existing = {r.source_key: r.content_hash for r in db.scalars(select(HistoricalVoucher).where(
        HistoricalVoucher.entity_id == entity_id, HistoricalVoucher.source_key.in_([r.source_key for r in rows])))}
    for row in rows:
        if row.source_key in existing and existing[row.source_key] != fingerprint(row):
            raise AppError("HISTORICAL_CONFLICT", "相同来源凭证内容不同，请核对后处理", status_code=409)
    # Archive functions commit independently. Recheck under lock after archiving.
    ef, _ = evidence.archive_evidence_file(db, storage, data=data, filename=file.filename or "historical.json",
        content_type="application/json", file_category="lemon_finance_vouchers", entity_id=entity_id, actor=actor)
    if ef.entity_id != entity_id or ef.file_category != "lemon_finance_vouchers":
        raise AppError("HISTORICAL_ARCHIVE_CONFLICT", "相同原件已归档到其他主体或分类", status_code=409)
    evidence.process_archived_evidence_file(db, storage, evidence_file=ef, batch_type="archive_raw",
        actor=actor, raw_bytes=data, auto_process=False)
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"historical:{entity_id}", 0))))
    existing = {r.source_key: r.content_hash for r in db.scalars(select(HistoricalVoucher).where(
        HistoricalVoucher.entity_id == entity_id, HistoricalVoucher.source_key.in_([r.source_key for r in rows])))}
    inserted = 0
    for row in rows:
        digest = fingerprint(row)
        if row.source_key in existing:
            if existing[row.source_key] != digest:
                raise AppError("HISTORICAL_CONFLICT", "相同来源凭证内容不同", status_code=409)
            continue
        db.add(HistoricalVoucher(entity_id=entity_id, source_key=row.source_key, period_ym=row.period,
            voucher_date=row.date, voucher_no=f"{row.voucher_word}-{row.voucher_number}"[:80],
            debit=sum(x.debit for x in row.lines), credit=sum(x.credit for x in row.lines),
            lines=[x.model_dump(mode="json") for x in row.lines], source_header=row.source_header,
            content_hash=digest, evidence_file_id=ef.id, created_by=actor.id))
        inserted += 1
    write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username, action="historical.import",
        resource_type="evidence_file", resource_id=ef.id, after_snapshot={"inserted": inserted, "total": len(rows)},
        ip_address=actor.ip_address)
    db.commit()
    return {"inserted": inserted, "duplicates": len(rows) - inserted, "evidence_file_id": ef.id}

@router.get("/movements")
def historical_movements(entity_id: int, period: str | None = None,
        _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    """Signed movements from imported vouchers only, without opening balances."""
    from sqlalchemy import text
    statement = text("""
        SELECT line->>'subject_code' AS code,
               max(line->>'subject_name') AS name,
               sum((line->>'debit')::numeric) AS debit,
               sum((line->>'credit')::numeric) AS credit
        FROM historical_vouchers h
        CROSS JOIN LATERAL jsonb_array_elements(h.lines) AS line
        WHERE h.entity_id = :entity_id
          AND (CAST(:period AS text) IS NULL OR h.period_ym = CAST(:period AS text))
        GROUP BY line->>'subject_code'
        ORDER BY line->>'subject_code'
    """)
    rows = db.execute(statement, {"entity_id": entity_id, "period": period}).mappings()
    return [{"code": r["code"], "name": r["name"], "debit": str(r["debit"]),
             "credit": str(r["credit"]), "net": str(r["debit"] - r["credit"])} for r in rows]


@router.get("/subject-detail")
def historical_subject_detail(entity_id: int, subject_code: str = Query(min_length=1, max_length=64),
        period: str | None = Query(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
        offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=200),
        _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    """Show original signed entries; do not infer balances or post imported vouchers."""
    from sqlalchemy import text
    base = """
        FROM historical_vouchers h
        CROSS JOIN LATERAL jsonb_array_elements(h.lines) WITH ORDINALITY AS entry(line, line_no)
        WHERE h.entity_id = :entity_id AND entry.line->>'subject_code' = :subject_code
          AND (CAST(:period AS text) IS NULL OR h.period_ym = CAST(:period AS text))
    """
    params = {"entity_id": entity_id, "subject_code": subject_code, "period": period,
              "offset": offset, "limit": limit}
    total = db.execute(text("SELECT count(*) " + base), params).scalar_one()
    rows = db.execute(text("""
        SELECT h.id, h.period_ym, h.voucher_date, h.voucher_no, h.evidence_file_id,
               entry.line_no, entry.line->>'subject_name' AS subject_name,
               entry.line->>'memo' AS memo, entry.line->>'debit' AS debit,
               entry.line->>'credit' AS credit
    """ + base + """
        ORDER BY h.voucher_date DESC, h.id DESC, entry.line_no
        OFFSET :offset LIMIT :limit
    """), params).mappings()
    return {"total": total, "rows": [{"voucher_id": r["id"], "period": r["period_ym"],
        "date": r["voucher_date"], "voucher_no": r["voucher_no"], "line_no": r["line_no"],
        "subject_name": r["subject_name"], "memo": r["memo"], "debit": r["debit"],
        "credit": r["credit"], "evidence_file_id": r["evidence_file_id"]} for r in rows]}
