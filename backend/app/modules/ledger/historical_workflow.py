"""Persist traceable workflow annotations for historical voucher lines."""
import hashlib
import json
from collections import Counter
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, Integer, String, UniqueConstraint, func, select, text
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.core.database import Base, get_db
from app.core.errors import AppError
from app.modules.foundation.deps import CurrentUser, require_roles
from app.modules.foundation.service import write_audit_log
from .historical import HistoricalVoucher, READ, WRITE
from .historical_classification import classify_workflow

router = APIRouter(prefix="/api/v1/ledger/historical/workflow-register", tags=["historical-ledger"])


class HistoricalWorkflowLine(Base):
    __tablename__ = "historical_workflow_lines"
    __table_args__ = (UniqueConstraint("voucher_id", "line_no", name="uq_historical_workflow_line"),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id"), nullable=False)
    voucher_id: Mapped[int] = mapped_column(ForeignKey("historical_vouchers.id"), nullable=False)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    category: Mapped[str] = mapped_column(String(48), nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


def workflow_annotations(vouchers):
    result = []
    for voucher in sorted(vouchers, key=lambda v: v.id):
        for n, line in enumerate(voucher.lines, 1):
            encoded = json.dumps({"source_key":voucher.source_key, "line_no":n, "line":line},
                                 ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
            result.append({"voucher_id":voucher.id, "line_no":n, "category":classify_workflow(line),
                "source_hash":hashlib.sha256(encoded.encode()).hexdigest(), "period":voucher.period_ym,
                "voucher_no":voucher.voucher_no, "line":line})
    return result


def annotation_plan(rows, stored):
    existing = {(r.voucher_id, r.line_no):r for r in stored}
    new, conflicts = [], []
    for row in rows:
        old = existing.get((row["voucher_id"], row["line_no"]))
        if not old:
            new.append(row)
        elif old.source_hash != row["source_hash"] or old.category != row["category"]:
            conflicts.append({"voucher_id":row["voucher_id"], "line_no":row["line_no"]})
    source_keys = {(r["voucher_id"], r["line_no"]) for r in rows}
    conflicts.extend({"voucher_id":k[0], "line_no":k[1]} for k in existing.keys() - source_keys)
    digest = hashlib.sha256(json.dumps([(r["voucher_id"],r["line_no"],r["category"],r["source_hash"])
        for r in rows], ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    return {"new":new, "conflicts":conflicts, "digest":digest}


def load_plan(db, entity_id):
    vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
        HistoricalVoucher.period_ym < "2026-06")).all()
    rows = workflow_annotations(vouchers)
    installed = bool(db.scalar(text("SELECT to_regclass('public.historical_workflow_lines')")))
    stored = db.scalars(select(HistoricalWorkflowLine).where(
        HistoricalWorkflowLine.entity_id == entity_id)).all() if installed else []
    return rows, stored, installed, annotation_plan(rows, stored)


@router.get("/preview")
def preview(entity_id: int, _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    rows, stored, installed, plan = load_plan(db, entity_id)
    return {"total":len(rows), "stored":len(stored), "new":len(plan["new"]), "conflicts":plan["conflicts"],
        "digest":plan["digest"], "schema_installed":installed,
        "categories":dict(Counter(r["category"] for r in rows))}


class RegisterRequest(BaseModel):
    entity_id: int
    digest: str
    confirm: bool = False


@router.post("/apply")
def apply(payload: RegisterRequest, actor: CurrentUser = Depends(require_roles(*WRITE)), db: Session = Depends(get_db)):
    if not payload.confirm:
        raise AppError("CONFIRM_REQUIRED", "请先确认历史分类草稿", status_code=422)
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
               {"key":f"historical-workflow:{payload.entity_id}"})
    rows, stored, installed, plan = load_plan(db, payload.entity_id)
    if not installed:
        raise AppError("SCHEMA_REQUIRED", "请先完成历史分类表迁移", status_code=409)
    if plan["conflicts"] or plan["digest"] != payload.digest:
        raise AppError("WORKFLOW_CONFLICT", "来源或分类已变化，请重新预览", status_code=409)
    for r in plan["new"]:
        db.add(HistoricalWorkflowLine(entity_id=payload.entity_id, voucher_id=r["voucher_id"],
            line_no=r["line_no"], category=r["category"], source_hash=r["source_hash"], created_by=actor.id))
    write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
        action="historical.workflow.register", resource_type="entity", resource_id=payload.entity_id,
        after_snapshot={"created":len(plan["new"]), "digest":plan["digest"]}, ip_address=actor.ip_address)
    db.commit()
    return {"created":len(plan["new"]), "existing":len(stored), "posting_allowed":False}


@router.get("")
def register(entity_id: int, category: str | None = None, offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200), _: CurrentUser = Depends(require_roles(*READ)),
        db: Session = Depends(get_db)):
    rows, stored, installed, plan = load_plan(db, entity_id)
    saved = {(r.voucher_id,r.line_no):r for r in stored}
    rows = [{**r, "category":saved[(r["voucher_id"],r["line_no"])].category,
             "source_changed":saved[(r["voucher_id"],r["line_no"])].source_hash != r["source_hash"]}
            for r in rows if (r["voucher_id"],r["line_no"]) in saved]
    categories = dict(Counter(r["category"] for r in rows))
    if category:
        rows = [r for r in rows if r["category"] == category]
    return {"total":len(rows), "rows":rows[offset:offset+limit], "categories":categories, "schema_installed":installed,
            "conflicts":plan["conflicts"], "posting_allowed":False}
