"""Reviewable operational drafts derived from historical accounting evidence."""
import hashlib
import json
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, String, Text, UniqueConstraint, func, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.core.database import Base, get_db
from app.core.errors import AppError
from app.modules.foundation.deps import CurrentUser, require_roles
from app.modules.foundation.service import write_audit_log
from .historical import HistoricalVoucher, READ, WRITE
from .historical_auxiliary import HistoricalAuxiliary
from .historical_classification import reconstruction_drafts
from .historical_trial import same_subject_name
from .models import Account

router = APIRouter(prefix="/api/v1/ledger/historical/operational-drafts", tags=["historical-ledger"])


class HistoricalOperationalDraft(Base):
    __tablename__ = "historical_operational_drafts"
    __table_args__ = (UniqueConstraint("voucher_id", "category", name="uq_hist_operational_voucher_category"),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id"), nullable=False)
    voucher_id: Mapped[int] = mapped_column(ForeignKey("historical_vouchers.id"), nullable=False)
    category: Mapped[str] = mapped_column(String(48), nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HistoricalDraftReview(Base):
    __tablename__ = "historical_draft_reviews"
    __table_args__ = (UniqueConstraint("draft_id", name="uq_historical_draft_review"),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    draft_id: Mapped[int] = mapped_column(ForeignKey("historical_operational_drafts.id"), nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_ids: Mapped[list] = mapped_column(JSONB, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False)
    reviewed_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


def draft_plan(drafts, stored):
    existing = {(r.voucher_id,r.category):r for r in stored}
    new, conflicts, keys = [], [], set()
    digest_rows = []
    for draft in drafts:
        key = (draft["voucher_id"],draft["category"])
        if key in keys:
            raise ValueError("Duplicate draft source")
        keys.add(key)
        encoded = json.dumps(draft,ensure_ascii=False,sort_keys=True,separators=(",",":"),default=str)
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        digest_rows.append((*key,digest))
        if key not in existing:
            new.append((draft,digest))
        elif existing[key].source_hash != digest:
            conflicts.append({"voucher_id":key[0],"category":key[1]})
    conflicts.extend({"voucher_id":k[0],"category":k[1]} for k in existing.keys()-keys)
    fingerprint = hashlib.sha256(json.dumps(sorted(digest_rows),separators=(",",":")).encode()).hexdigest()
    return new, conflicts, fingerprint


def handoff_proposal(draft, voucher, accounts):
    """Prepare module-specific fields only where source facts support them."""
    category = draft["category"]
    requirements = {
        "费用核算":["费用用途","承担业务及往来对象","对方科目"],
        "资金收付":["银行账户","原始流水及核销对象"],
        "存货核算":["采购来源","商品及数量","仓库及批次"],
        "销售成本结转":["销售出库","库存批次及成本"],
        "成本核算":["成本来源","业务单据及期间"],
        "收入核算":["收入确认依据","销售单或会务合同"],
        "往来核算":["往来对象","原始应收应付及核销"],
        "税费核算":["申报及抵扣依据","税额所属期间"],
        "职工薪酬":["工资社保明细","计提及发放依据"],
        "资产折旧":["资产卡片","启用日期及折旧政策"],
        "资产核算":["资产卡片","购置及处置依据"],
        "期末损益结转":["期间结账状态","结转范围"],
        "权益核算":["权益变动依据"],
    }
    proposal = {"destination":draft["destination"],"required_evidence":requirements.get(category,["原始单据"]),
                "fields":{"entity_id":voucher.entity_id,"period":voucher.period_ym,
                          "source_voucher_id":voucher.id},"posting_allowed":False}
    if category == "费用核算":
        expense_lines = []
        for line in draft["lines"]:
            account = accounts.get(line["subject_code"])
            debit, credit = Decimal(line["debit"]), Decimal(line["credit"])
            if (account and account.is_active and account.category == "expense"
                and same_subject_name(line["subject_name"],account.name,account.code)
                and debit > 0 and not credit):
                expense_lines.append({"line_no":line["line_no"],"account_id":account.id,
                    "account_code":account.code,"amount":str(debit),"description":line["memo"]})
        proposal["fields"]["expense_candidates"] = expense_lines
    return proposal


def load(db, entity_id):
    vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
        HistoricalVoucher.period_ym < "2026-10").order_by(HistoricalVoucher.id)).all()
    aux_installed = db.scalar(text("SELECT to_regclass('public.historical_auxiliary_snapshots')"))
    aux = db.scalar(select(HistoricalAuxiliary).where(HistoricalAuxiliary.entity_id == entity_id)) if aux_installed else None
    drafts = reconstruction_drafts(vouchers, aux.subjects if aux else {}, aux.masters if aux else {})
    accounts = {a.code:a for a in db.scalars(select(Account)).all()}
    by_id = {v.id:v for v in vouchers}
    for draft in drafts:
        draft["handoff"] = handoff_proposal(draft,by_id[draft["voucher_id"]],accounts)
    installed = bool(db.scalar(text("SELECT to_regclass('public.historical_operational_drafts')")))
    stored = db.scalars(select(HistoricalOperationalDraft).where(
        HistoricalOperationalDraft.entity_id == entity_id)).all() if installed else []
    return drafts, stored, installed, draft_plan(drafts, stored)


@router.get("/preview")
def preview(entity_id: int, _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    from collections import Counter
    drafts, stored, installed, (new, conflicts, digest) = load(db, entity_id)
    return {"total":len(drafts),"stored":len(stored),"new":len(new),"conflicts":conflicts,
        "digest":digest,"schema_installed":installed,"categories":dict(Counter(d["category"] for d in drafts)),
        "posting_allowed":False}


class ApplyRequest(BaseModel):
    entity_id: int
    digest: str = Field(min_length=64,max_length=64)
    confirm: bool = False


@router.post("/apply")
def apply(payload: ApplyRequest, actor: CurrentUser = Depends(require_roles(*WRITE)), db: Session = Depends(get_db)):
    from .archive_cutover import enabled
    if enabled(db, payload.entity_id):
        raise AppError("ARCHIVED_PERIOD", "柠檬云历史业务只读，不能创建或修改历史草稿", status_code=409)
    if not payload.confirm:
        raise AppError("CONFIRM_REQUIRED","请先确认业务反推草稿",status_code=422)
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key":f"historical-operational-drafts:{payload.entity_id}"})
    _, stored, installed, (new, conflicts, digest) = load(db, payload.entity_id)
    if not installed:
        raise AppError("SCHEMA_REQUIRED","请先迁移历史业务草稿表",status_code=409)
    if conflicts or digest != payload.digest:
        raise AppError("DRAFT_CONFLICT","来源已变化，请重新核对",status_code=409)
    for draft, source_hash in new:
        db.add(HistoricalOperationalDraft(entity_id=payload.entity_id,voucher_id=draft["voucher_id"],
            category=draft["category"],source_hash=source_hash,payload=draft,status="pending",created_by=actor.id))
    write_audit_log(db,actor_user_id=actor.id,actor_username=actor.username,
        action="historical.operational_drafts.create",resource_type="entity",resource_id=payload.entity_id,
        after_snapshot={"created":len(new),"digest":digest},ip_address=actor.ip_address)
    db.commit()
    return {"created":len(new),"existing":len(stored),"posting_allowed":False}


@router.get("")
def list_drafts(entity_id: int, category: str | None = None, offset: int = Query(0,ge=0),
        limit: int = Query(50,ge=1,le=200), _: CurrentUser = Depends(require_roles(*READ)),
        db: Session = Depends(get_db)):
    if not db.scalar(text("SELECT to_regclass('public.historical_operational_drafts')")):
        return {"total":0,"rows":[],"schema_installed":False}
    query = select(HistoricalOperationalDraft).where(HistoricalOperationalDraft.entity_id == entity_id)
    if category:
        query = query.where(HistoricalOperationalDraft.category == category)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(query.order_by(HistoricalOperationalDraft.id.desc()).offset(offset).limit(limit)).all()
    review_installed = bool(db.scalar(text("SELECT to_regclass('public.historical_draft_reviews')")))
    reviews = {r.draft_id:r for r in db.scalars(select(HistoricalDraftReview).where(
        HistoricalDraftReview.draft_id.in_([d.id for d in rows])))} if review_installed else {}
    return {"total":total,"schema_installed":True,"review_installed":review_installed,
        "rows":[{"id":r.id,"status":reviews[r.id].decision if r.id in reviews else r.status,
        "review_note":reviews[r.id].note if r.id in reviews else None,
        "evidence_ids":reviews[r.id].evidence_ids if r.id in reviews else [],
        "source_hash":r.source_hash,"draft":r.payload} for r in rows],"posting_allowed":False}


class ReviewRequest(BaseModel):
    entity_id: int
    source_hash: str = Field(min_length=64,max_length=64)
    decision: str
    note: str = Field(min_length=2,max_length=2000)
    evidence_ids: list[int] = Field(default_factory=list,max_length=20)


def validate_review(decision, note, evidence_ids):
    if decision not in ("confirmed","rejected") or len(note.strip()) < 2:
        raise AppError("INVALID_REVIEW","请填写有效审核结论和说明",status_code=422)
    if len(set(evidence_ids)) != len(evidence_ids) or any(i <= 0 for i in evidence_ids):
        raise AppError("INVALID_EVIDENCE","原件编号无效或重复",status_code=422)
    if decision == "confirmed" and not evidence_ids:
        raise AppError("EVIDENCE_REQUIRED","确认业务草稿需要关联原始业务凭据",status_code=422)


@router.post("/{draft_id}/review")
def review(draft_id: int, payload: ReviewRequest, actor: CurrentUser = Depends(require_roles(*WRITE)),
           db: Session = Depends(get_db)):
    from .archive_cutover import enabled
    if enabled(db, payload.entity_id):
        raise AppError("ARCHIVED_PERIOD", "柠檬云历史业务只读，不能创建或修改历史草稿", status_code=409)
    from app.modules.evidence.models import EvidenceFile
    validate_review(payload.decision,payload.note,payload.evidence_ids)
    if not db.scalar(text("SELECT to_regclass('public.historical_draft_reviews')")):
        raise AppError("SCHEMA_REQUIRED","请先迁移业务草稿审核表",status_code=409)
    draft = db.scalar(select(HistoricalOperationalDraft).where(
        HistoricalOperationalDraft.id == draft_id, HistoricalOperationalDraft.entity_id == payload.entity_id
    ).with_for_update())
    if not draft:
        raise AppError("DRAFT_NOT_FOUND","业务草稿不存在",status_code=404)
    if draft.source_hash != payload.source_hash:
        raise AppError("DRAFT_CONFLICT","草稿来源已变化",status_code=409)
    if db.scalar(select(HistoricalDraftReview.id).where(HistoricalDraftReview.draft_id == draft_id)):
        raise AppError("ALREADY_REVIEWED","草稿已有审核记录",status_code=409)
    if payload.evidence_ids:
        found = set(db.scalars(select(EvidenceFile.id).where(EvidenceFile.id.in_(payload.evidence_ids),
            EvidenceFile.entity_id == payload.entity_id)))
        if found != set(payload.evidence_ids):
            raise AppError("EVIDENCE_MISMATCH","原件不存在或不属于当前主体",status_code=422)
    db.add(HistoricalDraftReview(draft_id=draft_id,decision=payload.decision,source_hash=payload.source_hash,
        evidence_ids=payload.evidence_ids,note=payload.note.strip(),reviewed_by=actor.id))
    write_audit_log(db,actor_user_id=actor.id,actor_username=actor.username,
        action="historical.operational_drafts.review",resource_type="historical_operational_draft",
        resource_id=draft_id,after_snapshot={"decision":payload.decision,"evidence_ids":payload.evidence_ids},
        ip_address=actor.ip_address)
    db.commit()
    return {"id":draft_id,"decision":payload.decision,"posting_allowed":False}
