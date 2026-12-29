"""Local tax workflow. No network write or live mode is implemented."""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.foundation.deps import CurrentUser, require_roles
from app.modules.foundation.models import AuditLog, Entity, Party
from app.modules.foundation.service import write_audit_log
from app.modules.projects.models import ExhibitionContract, ExhibitionProject, ExhibitionInvoiceLink
from app.modules.coffee.models import SalesOrderLedger
from app.modules.business_bridge.models import alloc, classify
from app.modules.treasury.models import Invoice
from .models import TaxIssueRequest, TaxSyncJob, TaxVerification, TaxBankAccountMapping, TaxSubjectMapping, CloudInvoiceItem
from app.modules.treasury.models import BankAccount
from . import lemon_read, lemon_invoice, bank_reconciliation as bank_reconciliation_service, historical_backfill
from .lemon_read import read_finance, read_report, read_voucher_detail
from . import cloud_invoice_import, daily_invoice_sync
from app.modules.evidence.router import get_storage
from app.core.storage import StorageBackend

router = APIRouter(prefix="/api/v1/tax-integration", tags=["tax-integration"])
READ = ("owner", "finance_approver", "finance_clerk", "viewer", "auditor")
WRITE = ("owner", "finance_approver", "finance_clerk")
CENT = Decimal("0.01")


class Line(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    net: Decimal = Field(gt=0, max_digits=16, decimal_places=2)
    rate: Decimal = Field(ge=0, le=1, max_digits=6, decimal_places=4)


class IssueIn(BaseModel):
    entity_id: int
    idempotency_key: str = Field(min_length=16, max_length=128)
    source_type: Literal["exhibition_contract", "coffee_order"]
    source_id: int
    buyer_name: str = Field(min_length=1, max_length=128)
    buyer_tax_id: str = Field(default="", max_length=64)
    invoice_type: Literal["数电普通发票", "数电专用发票"]
    lines: list[Line] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_buyer(self):
        if not self.buyer_name.strip() or any(not x.name.strip() for x in self.lines):
            raise ValueError("购方名称和明细名称不能为空")
        if self.invoice_type == "数电专用发票" and not self.buyer_tax_id.strip():
            raise ValueError("专票需要购方税号")
        return self


def calculated(lines):
    result = []
    for line in lines:
        tax = (line.net * line.rate).quantize(CENT, rounding=ROUND_HALF_UP)
        result.append({"name": line.name.strip(), "net": str(line.net), "rate": str(line.rate),
                       "tax": str(tax), "total": str(line.net + tax)})
    return result, sum((Decimal(x["total"]) for x in result), Decimal(0))


def audit(db, actor, action, resource):
    write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
                    action=action, resource_type="tax_integration", resource_id=resource,
                    ip_address=actor.ip_address)


def entity_check(db, entity_id):
    entity = db.get(Entity, entity_id)
    if not entity or not entity.is_active:
        raise AppError("ENTITY_INVALID", "经营主体不存在或已停用", status_code=422)
    return entity


@router.get("/cloud-finance/default-entity")
def cloud_default_entity(db: Session = Depends(get_db), _: CurrentUser = Depends(require_roles(*READ))):
    configured_id = get_settings().lemonclaw_entity_id
    if not configured_id:
        raise AppError("LEMON_ENTITY_NOT_CONFIGURED", "尚未配置柠檬云绑定主体", status_code=503)
    entity = entity_check(db, configured_id)
    return {"id": entity.id, "name": entity.name}


@router.get("/cloud-finance/periods")
def cloud_periods(
    entity_id: int,
    include_unopened_invoice_months: bool = False,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*READ)),
):
    rows = read_finance(entity_check(db, entity_id))
    if include_unopened_invoice_months:
        return daily_invoice_sync.extend_with_calendar_months_through_today(rows)
    return rows


@router.get("/cloud-finance/subject-mapping-preview")
def cloud_subject_mapping_preview(entity_id: int, db: Session = Depends(get_db),
                                  _: CurrentUser = Depends(require_roles(*READ))):
    from app.modules.ledger.models import Account
    subjects = lemon_read.read_subjects(entity_check(db, entity_id))
    local = list(db.scalars(select(Account).order_by(Account.code)))
    by_code = {a.code: a for a in local}
    by_id = {a.id: a for a in local}
    mappings = {m.cloud_code: m for m in db.scalars(select(TaxSubjectMapping).where(
        TaxSubjectMapping.entity_id == entity_id,
        TaxSubjectMapping.book_key == lemon_read.book_fingerprint()))}
    def present_account(a):
        return {"id": a.id, "code": a.code, "name": a.name, "active": a.is_active,
                "category": a.category, "side": a.normal_side,
                "requires_party": a.requires_party, "requires_business_line": a.requires_business_line,
                "requires_project": a.requires_project} if a else None
    return {"subjects": [{**row, "local": present_account(by_code.get(row["code"])),
                          "mapped": present_account(by_id.get(mappings[row["code"]].account_id))
                          if row["code"] in mappings else None,
                          "mapped_cloud_name": mappings[row["code"]].cloud_name
                          if row["code"] in mappings else None} for row in subjects],
            "accounts": [present_account(a) for a in local if a.is_active],
            "local_count": len(local)}


class SubjectMappingIn(BaseModel):
    entity_id: int
    cloud_code: str = Field(min_length=1, max_length=64)
    cloud_name: str = Field(min_length=1, max_length=255)
    account_id: int
    account_code: str = Field(min_length=1, max_length=32)
    account_name: str = Field(min_length=1, max_length=128)
    account_side: Literal["debit", "credit"]
    account_category: str = Field(min_length=1, max_length=24)
    confirmed: bool = False


@router.post("/cloud-finance/subject-mapping")
def save_subject_mapping(payload: SubjectMappingIn, db: Session = Depends(get_db),
                         actor: CurrentUser = Depends(require_roles("owner", "finance_approver"))):
    from app.modules.ledger.models import Account
    if not payload.confirmed:
        raise AppError("CONFIRM_REQUIRED", "请先核对科目和辅助核算要求", status_code=422)
    entity = entity_check(db, payload.entity_id)
    subject = next((r for r in lemon_read.read_subjects(entity) if r["code"] == payload.cloud_code), None)
    if not subject or len(subject["name"]) > 255:
        raise AppError("SUBJECT_INVALID", "云端科目不存在或名称过长", status_code=422)
    if subject["name"] != payload.cloud_name:
        raise AppError("SUBJECT_CHANGED", "云端科目已变化，请重新读取后确认", status_code=409)
    db.execute(select(Entity.id).where(Entity.id == entity.id).with_for_update())
    account = db.scalar(select(Account).where(Account.id == payload.account_id).with_for_update())
    if not account or not account.is_active:
        raise AppError("ACCOUNT_INVALID", "本地科目不存在或已停用", status_code=422)
    if (account.code, account.name, account.normal_side, account.category) != (
            payload.account_code, payload.account_name, payload.account_side, payload.account_category):
        raise AppError("ACCOUNT_CHANGED", "本地科目已变化，请重新读取后确认", status_code=409)
    key = lemon_read.book_fingerprint()
    row = db.scalar(select(TaxSubjectMapping).where(TaxSubjectMapping.entity_id == entity.id,
        TaxSubjectMapping.book_key == key, TaxSubjectMapping.cloud_code == subject["code"]))
    before = {"account_id": row.account_id, "cloud_name": row.cloud_name} if row else None
    if not row:
        row = TaxSubjectMapping(entity_id=entity.id, book_key=key, cloud_code=subject["code"])
        db.add(row)
    row.cloud_name = subject["name"]
    row.account_id = account.id
    row.updated_by = actor.id
    db.flush()
    write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
        action="tax.subject_mapping", resource_type="tax_integration", resource_id=row.id,
        before_snapshot=before, after_snapshot={"account_id": account.id, "cloud_code": subject["code"],
                                                  "cloud_name": subject["name"]}, ip_address=actor.ip_address)
    db.commit()
    return {"cloud_code": row.cloud_code, "account_id": row.account_id}


@router.get("/cloud-finance/voucher-push-preview")
def cloud_voucher_push_preview(
    entity_id: int,
    period_ym: str = Query(min_length=7, max_length=7),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*READ)),
):
    from .voucher_push import preview_voucher_push
    entity_check(db, entity_id)
    return preview_voucher_push(db, entity_id, period_ym)


@router.get("/cloud-finance/parallel-test")
def cloud_parallel_test(
    entity_id: int,
    period_ym: str = Query(min_length=7, max_length=7),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*READ)),
):
    from .parallel_test import run_parallel_test
    return run_parallel_test(db, entity_check(db, entity_id), period_ym)


@router.get("/cloud-finance/trial-balance")
def cloud_trial_balance(entity_id: int, period_id: int, db: Session = Depends(get_db),
                        _: CurrentUser = Depends(require_roles(*READ))):
    return read_finance(entity_check(db, entity_id), period_id)


@router.get("/cloud-finance/reports/{kind}")
def cloud_report(kind: Literal["vouchers", "bank", "purchase", "sales", "general", "detail"],
                 entity_id: int, period_id: int, page: int = Query(default=1, ge=1, le=10000),
                 bank_id: str | None = Query(default=None, max_length=64),
                 db: Session = Depends(get_db), _: CurrentUser = Depends(require_roles(*READ))):
    result = read_report(entity_check(db, entity_id), kind, period_id, page, bank_id)
    if kind in ("purchase", "sales"):
        rows = result["rows"]
        numbers = {r["发票号码"].strip() for r in rows if r.get("发票号码", "").strip()}
        records = db.execute(select(Invoice.invoice_no, Invoice.total_amount).where(
            Invoice.entity_id == entity_id,
            Invoice.direction == ("input" if kind == "purchase" else "output"),
            Invoice.invoice_no.in_(numbers))).all() if numbers else []
        local = {}
        for number, total in records:
            local.setdefault(number, []).append(total)
        for row in rows:
            number = row.get("发票号码", "").strip()
            matches = local.get(number, [])
            if not number:
                row["本地核对"] = "缺少号码"
            elif not matches:
                row["本地核对"] = "本地未找到"
            elif len(matches) > 1:
                row["本地核对"] = "本地号码重复，待核对"
            else:
                try:
                    cloud_total = Decimal(row["价税合计"].replace(",", "").strip())
                    if not cloud_total.is_finite():
                        raise ValueError("invalid total")
                    row["本地核对"] = "金额一致" if cloud_total == matches[0] else "金额差异"
                except (KeyError, ArithmeticError, ValueError):
                    row["本地核对"] = "号码匹配，金额待核对"
    return result


@router.get("/cloud-finance/voucher-detail")
def cloud_voucher_detail(entity_id: int, period_id: int, voucher_id: int,
                         page: int = Query(default=1, ge=1, le=10000),
                         db: Session = Depends(get_db), _: CurrentUser = Depends(require_roles(*READ))):
    return read_voucher_detail(entity_check(db, entity_id), period_id, voucher_id, page)


@router.get("/cloud-finance/invoice-preview")
def cloud_invoice_preview(entity_id: int, period_id: int, direction: Literal["input", "output"],
                          number: str = Query(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9-]+$"),
                          db: Session = Depends(get_db), _: CurrentUser = Depends(require_roles(*READ))):
    snapshot, digest, existing = cloud_invoice_import.preview(
        db, entity_check(db, entity_id), direction, period_id, number)
    return {"snapshot": snapshot, "digest": digest, "existing_id": existing}


class CloudInvoiceConfirm(BaseModel):
    entity_id: int
    period_id: int
    direction: Literal["input", "output"]
    number: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9-]+$")
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmed: bool = False


@router.post("/cloud-finance/invoice-confirm")
def cloud_invoice_confirm(payload: CloudInvoiceConfirm, db: Session = Depends(get_db),
                          storage: StorageBackend = Depends(get_storage),
                          actor: CurrentUser = Depends(require_roles(*WRITE))):
    if not payload.confirmed:
        raise AppError("CONFIRM_REQUIRED", "请先确认发票预览", status_code=422)
    return cloud_invoice_import.confirm(db, storage, entity_check(db, payload.entity_id),
        payload.direction, payload.period_id, payload.number, payload.digest, actor)


@router.get("/cloud-finance/invoice-sync-preview")
def cloud_invoice_sync_preview(entity_id: int, period_id: int, direction: Literal["input", "output"],
                               db: Session = Depends(get_db), _: CurrentUser = Depends(require_roles(*READ))):
    data = cloud_invoice_import.preview_period(db, entity_check(db, entity_id), direction, period_id)
    # Strip internal snapshot/patch payloads before returning over HTTP.
    clean_items = [{k: v for k, v in item.items() if not k.startswith("_")} for item in data["items"]]
    return {"summary": data["summary"], "items": clean_items, "truncated": data["truncated"]}


class CloudInvoiceSyncItem(BaseModel):
    number: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9-]+$")
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class CloudInvoiceSyncConfirm(BaseModel):
    entity_id: int
    period_id: int
    direction: Literal["input", "output"]
    items: list[CloudInvoiceSyncItem] = Field(min_length=1, max_length=200)
    confirmed: bool = False


@router.post("/cloud-finance/invoice-sync-confirm")
def cloud_invoice_sync_confirm(payload: CloudInvoiceSyncConfirm, db: Session = Depends(get_db),
                               storage: StorageBackend = Depends(get_storage),
                               actor: CurrentUser = Depends(require_roles(*WRITE))):
    if not payload.confirmed:
        raise AppError("CONFIRM_REQUIRED", "请先确认批量同步预览", status_code=422)
    return cloud_invoice_import.confirm_batch(
        db,
        storage,
        entity_check(db, payload.entity_id),
        payload.direction,
        payload.period_id,
        [{"number": x.number, "digest": x.digest} for x in payload.items],
        actor,
    )


class CloudInvoiceRecentSyncRequest(BaseModel):
    entity_id: int
    mode: Literal["incremental", "all", "range", "latest", "until"] = "incremental"
    months: int = Field(default=2, ge=1, le=12)
    start_ym: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    end_ym: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    start_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    after_ym: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    batch_size: int = Field(default=4, ge=1, le=12)
    force_all: bool = False
    direction: Literal["both", "input", "output"] = "both"
    confirmed: bool = False


@router.get("/cloud-finance/invoice-sync-history")
def cloud_invoice_sync_history(
    entity_id: int,
    limit: int = Query(default=10, ge=1, le=50),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*READ)),
):
    entity_check(db, entity_id)
    rows = db.scalars(
        select(TaxSyncJob)
        .where(TaxSyncJob.entity_id == entity_id, TaxSyncJob.status != "mock_completed")
        .order_by(TaxSyncJob.created_at.desc(), TaxSyncJob.id.desc())
        .limit(limit)
    ).all()
    return [
        {
            "id": r.id,
            "period_ym": r.period_ym,
            "direction": r.direction,
            "status": r.status,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


@router.get("/cloud-finance/invoice-sync-latest-report")
def cloud_invoice_sync_latest_report(
    entity_id: int,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*READ)),
):
    entity_check(db, entity_id)
    row = db.scalar(
        select(AuditLog)
        .where(
            AuditLog.action == "tax.lemon_invoice.daily_sync",
            AuditLog.resource_type == "entity",
            AuditLog.resource_id == str(entity_id),
        )
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(1)
    )
    if not row:
        return None
    snap = row.after_snapshot if isinstance(row.after_snapshot, dict) else {}
    raw_items = snap.get("attention_items")
    attention_items = raw_items if isinstance(raw_items, list) else []
    attention_total = int(snap.get("attention_total") or (int(snap.get("review_count") or 0) + int(snap.get("mismatch_count") or 0)))
    return {
        "audit_id": row.id,
        "synced_at": row.created_at.isoformat() if row.created_at else None,
        "trigger": str(snap.get("trigger") or ""),
        "imported_count": int(snap.get("imported_count") or 0),
        "duplicate_count": int(snap.get("duplicate_count") or 0),
        "mismatch_count": int(snap.get("mismatch_count") or 0),
        "review_count": int(snap.get("review_count") or 0),
        "failed_count": int(snap.get("failed_count") or 0),
        "failed_periods": int(snap.get("failed_periods") or 0),
        "latest_cloud_period_ym": snap.get("latest_cloud_period_ym"),
        "latest_cloud_issue_date": snap.get("latest_cloud_issue_date"),
        "latest_cloud_entry_date": snap.get("latest_cloud_entry_date"),
        "late_entry_backfill_yms": snap.get("late_entry_backfill_yms") if isinstance(snap.get("late_entry_backfill_yms"), list) else [],
        "late_entry_truncated": bool(snap.get("late_entry_truncated")),
        "late_entry_truncated_directions": (
            snap.get("late_entry_truncated_directions")
            if isinstance(snap.get("late_entry_truncated_directions"), list)
            else []
        ),
        "needs_review_periods": int(snap.get("needs_review_periods") or 0),
        "uncredited_input_count": snap.get("uncredited_input_count"),
        "attention_total": attention_total,
        "attention_truncated": bool(snap.get("attention_truncated")),
        "attention_items": attention_items,
    }


def _validate_recent_sync_request(db: Session, payload: CloudInvoiceRecentSyncRequest) -> Entity:
    if not payload.confirmed:
        raise AppError("CONFIRM_REQUIRED", "请先确认同步操作", status_code=422)
    if payload.mode == "until" and not payload.end_ym:
        raise AppError("END_MONTH_REQUIRED", "请选择截止月份", status_code=422)
    if payload.mode == "range" and not any((payload.start_date, payload.end_date, payload.start_ym, payload.end_ym)):
        raise AppError("RANGE_REQUIRED", "请选择需要拉取的日期范围或会计月份范围", status_code=422)
    if payload.start_date or payload.end_date:
        try:
            sd = date.fromisoformat(payload.start_date) if payload.start_date else None
            ed = date.fromisoformat(payload.end_date) if payload.end_date else None
        except ValueError:
            raise AppError("INVALID_DATE_RANGE", "开票日期格式无效，请选择有效日历日期", status_code=422)
        if sd and ed and sd > ed:
            raise AppError("INVALID_DATE_RANGE", "起始日期不能晚于结束日期", status_code=422)
    if payload.start_ym and payload.end_ym and payload.start_ym > payload.end_ym:
        raise AppError("INVALID_MONTH_RANGE", "起始月份不能晚于截止月份", status_code=422)
    return entity_check(db, payload.entity_id)


def _describe_sync_job(payload: CloudInvoiceRecentSyncRequest) -> str:
    dir_cn = "进销项" if payload.direction == "both" else ("进项" if payload.direction == "input" else "销项")
    if payload.mode == "incremental":
        scope = f"增量补齐+复查近{payload.months}期"
    elif payload.mode == "all":
        scope = "一键全部拉取" if payload.force_all else "全部期间智能补漏"
    elif payload.mode == "range":
        if payload.start_date or payload.end_date:
            scope = f"日期 {payload.start_date or '最早'}~{payload.end_date or '最新'}"
        else:
            scope = f"期间 {payload.start_ym or '最早'}~{payload.end_ym or '最新'}"
    elif payload.mode == "until":
        scope = f"截止 {payload.end_ym}"
    else:
        scope = f"最新 {payload.months} 期"
    return f"柠檬云{dir_cn} · {scope}"


def run_recent_sync_from_payload(
    db: Session,
    storage: StorageBackend,
    entity: Entity,
    actor: CurrentUser,
    payload: CloudInvoiceRecentSyncRequest,
    *,
    batch_paginated: bool = True,
    progress_callback=None,
) -> dict:
    directions: tuple[Literal["input", "output"], ...] = (
        ("input", "output") if payload.direction == "both" else (payload.direction,)
    )
    cap = payload.batch_size if batch_paginated else None
    after = payload.after_ym if batch_paginated else None
    if payload.mode == "incremental":
        return daily_invoice_sync.sync_recent_periods(
            db,
            storage,
            entity,
            actor,
            months=0,
            after_ym=after,
            skip_synced=True,
            recheck_recent=payload.months,
            max_periods=cap,
            oldest_first_cap=bool(cap),
            directions=directions,
            delay_seconds=0.2,
            dry_run=False,
            trigger="manual_incremental",
            include_unopened_months=True,
            use_bulk_range_read=True,
            entry_lookback_days=30,
            check_uncredited=("input" in directions),
            progress_callback=progress_callback,
        )
    if payload.mode == "all":
        return daily_invoice_sync.sync_recent_periods(
            db,
            storage,
            entity,
            actor,
            months=0,
            after_ym=after,
            skip_synced=not payload.force_all,
            recheck_recent=2,
            max_periods=cap,
            oldest_first_cap=bool(cap),
            directions=directions,
            delay_seconds=0.2,
            dry_run=False,
            trigger="manual_all",
            include_unopened_months=True,
            use_bulk_range_read=True,
            entry_lookback_days=30 if not payload.force_all else 0,
            check_uncredited=("input" in directions),
            progress_callback=progress_callback,
        )
    if payload.mode == "range":
        return daily_invoice_sync.sync_recent_periods(
            db,
            storage,
            entity,
            actor,
            months=0,
            start_ym=payload.start_ym,
            end_ym=payload.end_ym,
            start_date=payload.start_date,
            end_date=payload.end_date,
            after_ym=after,
            skip_synced=False,
            max_periods=cap,
            oldest_first_cap=bool(cap),
            directions=directions,
            delay_seconds=0.2,
            dry_run=False,
            trigger="manual_range",
            include_unopened_months=True,
            use_bulk_range_read=True,
            check_uncredited=("input" in directions),
            progress_callback=progress_callback,
        )
    return daily_invoice_sync.sync_recent_periods(
        db,
        storage,
        entity,
        actor,
        months=payload.months,
        start_ym=payload.start_ym if payload.mode == "until" else None,
        end_ym=payload.end_ym if payload.mode == "until" else None,
        after_ym=after if payload.mode == "until" else None,
        max_periods=cap if payload.mode == "until" else None,
        oldest_first_cap=bool(cap and payload.mode == "until"),
        directions=directions,
        delay_seconds=0.2,
        dry_run=False,
        trigger=f"manual_{payload.mode}",
        include_unopened_months=True,
        use_bulk_range_read=True,
        check_uncredited=("input" in directions),
        progress_callback=progress_callback,
    )


@router.post("/cloud-finance/invoice-sync-recent")
def cloud_invoice_sync_recent(
    payload: CloudInvoiceRecentSyncRequest,
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
    actor: CurrentUser = Depends(require_roles(*WRITE)),
):
    entity = _validate_recent_sync_request(db, payload)
    return run_recent_sync_from_payload(db, storage, entity, actor, payload, batch_paginated=True)


@router.post("/cloud-finance/invoice-sync-queue", status_code=202)
def cloud_invoice_sync_queue(
    payload: CloudInvoiceRecentSyncRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*WRITE)),
):
    from app.modules.treasury.invoice_queue import enqueue_lemon_sync

    entity = _validate_recent_sync_request(db, payload)
    label = _describe_sync_job(payload)
    job_id, deduplicated = enqueue_lemon_sync(payload.model_dump(), actor.id, entity.id, label)
    return {"job_id": job_id, "deduplicated": deduplicated, "name": label}


@router.post("/cloud-finance/invoice-sync-drain/{job_id}")
def cloud_invoice_sync_drain(
    job_id: int,
    _: CurrentUser = Depends(require_roles(*WRITE)),
):
    from app.modules.treasury.invoice_queue import drain_lemon_sync

    return {"handled": drain_lemon_sync(job_id)}


class CloudInvoiceMetadataBackfillRequest(BaseModel):
    entity_id: int
    start_date: str = Field(default="2020-01-01", pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    direction: Literal["both", "input", "output"] = "both"
    dry_run: bool = True
    confirmed: bool = False


@router.post("/cloud-finance/invoice-metadata-backfill")
def cloud_invoice_metadata_backfill(
    payload: CloudInvoiceMetadataBackfillRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles("owner", "finance_approver")),
):
    """Read-only preview (dry_run=True) or confirmed idempotent backfill of counterparty tax IDs and input VAT certifications."""
    from .cloud_invoice_metadata_backfill import backfill_cloud_invoice_metadata

    if not payload.dry_run and not payload.confirmed:
        raise AppError("CONFIRM_REQUIRED", "正式回填存量发票元数据前必须先完成预检并显式确认", status_code=422)
    try:
        sd = date.fromisoformat(payload.start_date)
        ed = date.fromisoformat(payload.end_date) if payload.end_date else None
    except ValueError:
        raise AppError("INVALID_DATE_RANGE", "日期格式无效，请使用 YYYY-MM-DD", status_code=422)
    if ed and sd > ed:
        raise AppError("INVALID_DATE_RANGE", "起始日期不能晚于结束日期", status_code=422)
    entity = entity_check(db, payload.entity_id)
    directions: tuple[Literal["input", "output"], ...] = (
        ("input", "output") if payload.direction == "both" else (payload.direction,)
    )
    return backfill_cloud_invoice_metadata(
        db,
        entity,
        actor,
        start_date=payload.start_date,
        end_date=payload.end_date,
        directions=directions,
        dry_run=payload.dry_run,
    )


def source_info(db, entity_id, kind, source_id, lock=False):
    if kind == "exhibition_contract":
        q = select(ExhibitionContract, ExhibitionProject).join(
            ExhibitionProject, ExhibitionProject.id == ExhibitionContract.project_id
        ).where(ExhibitionContract.id == source_id, ExhibitionProject.entity_id == entity_id,
                ExhibitionContract.direction == "income", ExhibitionContract.status.in_(("signed", "performing", "completed")))
        if lock:
            q = q.with_for_update(of=ExhibitionContract)
        pair = db.execute(q).first()
        if not pair:
            raise AppError("SOURCE_INVALID", "收入合同不存在或主体不匹配", status_code=404)
        contract, project = pair
        party = db.get(Party, contract.party_id) if contract.party_id else None
        issued = db.scalar(select(func.coalesce(func.sum(classify.c.net + classify.c.tax), 0))
            .select_from(ExhibitionInvoiceLink).join(classify, classify.c.id == ExhibitionInvoiceLink.claim_id)
            .join(alloc, alloc.c.id == classify.c.allocation_id).join(Invoice, Invoice.id == alloc.c.invoice_id)
            .where(ExhibitionInvoiceLink.contract_id == source_id, classify.c.active.is_(True),
                   alloc.c.active.is_(True), Invoice.direction == "output", Invoice.tax_status != "void"))
        return {"id": contract.id, "label": contract.contract_no + " · " + contract.name,
                "gross": contract.gross_amount, "issued": issued, "project_id": project.id,
                "buyer_name": party.name if party else "", "buyer_tax_id": (party.tax_id or "") if party else ""}
    q = select(SalesOrderLedger).where(SalesOrderLedger.id == source_id, SalesOrderLedger.entity_id == entity_id)
    if lock:
        q = q.with_for_update()
    order = db.scalar(q)
    if not order:
        raise AppError("SOURCE_INVALID", "销售单不存在或主体不匹配", status_code=404)
    # Sales ledger does not establish a B2B buyer or reliable invoice allocation.
    # Require explicit reconciliation before permitting an issuance workflow.
    raise AppError("COFFEE_MAPPING_REQUIRED", "咖啡销售单尚无可靠的购方及开票分配映射，请先完成映射", status_code=409)


def present(row):
    return {"id": row.id, "entity_id": row.entity_id, "source_type": row.source_type,
            "source_id": row.source_id, "buyer_name": row.buyer_name, "buyer_tax_id": row.buyer_tax_id,
            "invoice_type": row.invoice_type, "lines": row.lines, "total": str(row.total),
            "status": row.status, "created_at": row.created_at}


@router.get("/status")
def status(_: CurrentUser = Depends(require_roles(*READ))):
    cfg = get_settings()
    return {"mode": "mock", "live_enabled": False, "provider_connected": False,
            "cloud_finance_read_configured": cfg.app_env == "development" and cfg.lemonclaw_read_enabled,
            "message": "开票与采票为本地演练；云财务只读连接单独验证"}


@router.get("/sources")
def sources(entity_id: int, db: Session = Depends(get_db), _: CurrentUser = Depends(require_roles(*READ))):
    entity_check(db, entity_id)
    rows = db.execute(select(ExhibitionContract).join(ExhibitionProject,
        ExhibitionProject.id == ExhibitionContract.project_id).where(
        ExhibitionProject.entity_id == entity_id, ExhibitionContract.direction == "income",
        ExhibitionContract.status.in_(("signed", "performing", "completed")))
        .order_by(ExhibitionContract.id.desc()).limit(200)).scalars()
    return [{"id": r.id, "label": r.contract_no + " · " + r.name} for r in rows]


@router.get("/sources/{source_id}")
def source_detail(source_id: int, entity_id: int, db: Session = Depends(get_db),
                  _: CurrentUser = Depends(require_roles(*READ))):
    info = source_info(db, entity_id, "exhibition_contract", source_id)
    return {**info, "gross": str(info["gross"]), "issued": str(info["issued"])}


@router.get("/requests")
def requests(entity_id: int, db: Session = Depends(get_db), _: CurrentUser = Depends(require_roles(*READ))):
    return [present(r) for r in db.scalars(select(TaxIssueRequest).where(
        TaxIssueRequest.entity_id == entity_id).order_by(TaxIssueRequest.id.desc()).limit(200))]


@router.post("/requests")
def draft(payload: IssueIn, db: Session = Depends(get_db), actor: CurrentUser = Depends(require_roles(*WRITE))):
    entity_check(db, payload.entity_id)
    # Serialize same-key retries and lock the source when checking its remaining amount.
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(payload.idempotency_key, 0))))
    old = db.scalar(select(TaxIssueRequest).where(TaxIssueRequest.idempotency_key == payload.idempotency_key))
    lines, total = calculated(payload.lines)
    if old:
        if (old.entity_id, old.source_type, old.source_id, old.buyer_name, old.buyer_tax_id,
            old.invoice_type, old.lines) != (payload.entity_id, payload.source_type, payload.source_id,
            payload.buyer_name.strip(), payload.buyer_tax_id.strip(), payload.invoice_type, lines):
            raise AppError("KEY_CONFLICT", "该请求编号已用于其他资料", status_code=409)
        return present(old)
    info = source_info(db, payload.entity_id, payload.source_type, payload.source_id, lock=True)
    if total > info["gross"] - info["issued"]:
        raise AppError("OVER_LIMIT", "本次金额超过合同剩余可开金额", status_code=409)
    row = TaxIssueRequest(entity_id=payload.entity_id, idempotency_key=payload.idempotency_key,
        source_type=payload.source_type, source_id=payload.source_id, buyer_name=payload.buyer_name.strip(),
        buyer_tax_id=payload.buyer_tax_id.strip(), invoice_type=payload.invoice_type, lines=lines,
        total=total, status="draft", created_by=actor.id)
    db.add(row)
    db.flush()
    audit(db, actor, "tax.draft", row.id)
    db.commit()
    return present(row)


class Confirm(BaseModel):
    confirmed: bool


@router.post("/requests/{request_id}/simulate")
def simulate(request_id: int, payload: Confirm, db: Session = Depends(get_db),
             actor: CurrentUser = Depends(require_roles("owner", "finance_approver"))):
    row = db.scalar(select(TaxIssueRequest).where(TaxIssueRequest.id == request_id).with_for_update())
    if not row:
        raise AppError("NOT_FOUND", "申请不存在", status_code=404)
    if not payload.confirmed:
        raise AppError("CONFIRM_REQUIRED", "请先确认当前资料", status_code=422)
    if row.status == "mock_completed":
        return present(row)
    if row.status != "draft":
        raise AppError("INVALID_STATE", "申请状态不可演练", status_code=409)
    info = source_info(db, row.entity_id, row.source_type, row.source_id, lock=True)
    if row.total > info["gross"] - info["issued"]:
        raise AppError("OVER_LIMIT", "合同剩余金额已变化，请重新核对", status_code=409)
    row.status = "mock_completed"
    row.confirmed_by = actor.id
    audit(db, actor, "tax.simulate", row.id)
    db.commit()
    return present(row)


class VerifyIn(BaseModel):
    entity_id: int
    invoice_no: str = Field(min_length=1, max_length=64)


@router.post("/verify-local")
def verify_local(payload: VerifyIn, db: Session = Depends(get_db), actor: CurrentUser = Depends(require_roles(*WRITE))):
    entity_check(db, payload.entity_id)
    duplicate = bool(db.scalar(select(Invoice.id).where(Invoice.entity_id == payload.entity_id,
                                                        Invoice.invoice_no == payload.invoice_no.strip()).limit(1)))
    row = TaxVerification(entity_id=payload.entity_id, invoice_no=payload.invoice_no.strip(),
                          local_duplicate=duplicate, verify_status="not_verified", verified_by=actor.id)
    db.add(row)
    db.flush()
    audit(db, actor, "tax.verify_local", row.id)
    db.commit()
    return {"id": row.id, "local_duplicate": duplicate, "verify_status": "not_verified"}


class SyncIn(BaseModel):
    entity_id: int
    period_ym: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    direction: Literal["input", "output", "all"]


@router.post("/sync-mock")
def sync_mock(payload: SyncIn, db: Session = Depends(get_db), actor: CurrentUser = Depends(require_roles(*WRITE))):
    entity_check(db, payload.entity_id)
    row = TaxSyncJob(entity_id=payload.entity_id, period_ym=payload.period_ym,
                     direction=payload.direction, status="mock_completed", triggered_by=actor.id)
    db.add(row)
    db.flush()
    audit(db, actor, "tax.sync_mock", row.id)
    db.commit()
    return {"id": row.id, "status": row.status, "fetched": 0, "message": "演练任务，无外部数据"}


@router.get("/sync-jobs")
def sync_jobs(entity_id: int, db: Session = Depends(get_db), _: CurrentUser = Depends(require_roles(*READ))):
    return [{"id": r.id, "period_ym": r.period_ym, "direction": r.direction, "status": r.status}
            for r in db.scalars(select(TaxSyncJob).where(TaxSyncJob.entity_id == entity_id)
                                .order_by(TaxSyncJob.id.desc()).limit(100))]


class BankMappingIn(BaseModel):
    entity_id: int
    cloud_account_id: str = Field(min_length=1, max_length=64)
    bank_account_id: int
    confirmed: bool = False


@router.get("/cloud-finance/bank-mappings")
def bank_mappings(entity_id: int, db: Session = Depends(get_db), _: CurrentUser = Depends(require_roles(*READ))):
    entity = entity_check(db, entity_id)
    cloud = lemon_read.read_bank_accounts(entity)
    key = lemon_read.book_fingerprint()
    mappings = db.scalars(select(TaxBankAccountMapping).where(
        TaxBankAccountMapping.entity_id == entity_id, TaxBankAccountMapping.book_key == key))
    local = db.scalars(select(BankAccount).where(BankAccount.entity_id == entity_id, BankAccount.is_active.is_(True)))
    return {"cloud": cloud, "local": [{"id": a.id, "name": a.account_name, "currency": a.currency_code}
            for a in local], "mappings": [{"cloud_id": m.cloud_account_id, "local_id": m.bank_account_id}
            for m in mappings]}


@router.post("/cloud-finance/bank-mappings")
def save_bank_mapping(payload: BankMappingIn, db: Session = Depends(get_db),
                      actor: CurrentUser = Depends(require_roles("owner", "finance_approver"))):
    if not payload.confirmed:
        raise AppError("CONFIRM_REQUIRED", "请先确认两个账户属于同一银行账户及币别", status_code=422)
    entity = entity_check(db, payload.entity_id)
    cloud = lemon_read.read_bank_accounts(entity)
    if not any(a["id"] == payload.cloud_account_id for a in cloud):
        raise AppError("LEMON_BANK_INVALID", "云端账户不属于当前账套", status_code=422)
    db.execute(select(Entity.id).where(Entity.id == entity.id).with_for_update())
    local = db.get(BankAccount, payload.bank_account_id)
    if not local or local.entity_id != entity.id or not local.is_active:
        raise AppError("BANK_INVALID", "本地账户不存在或不属于该主体", status_code=422)
    key = lemon_read.book_fingerprint()
    existing = db.scalar(select(TaxBankAccountMapping).where(TaxBankAccountMapping.entity_id == entity.id,
        TaxBankAccountMapping.book_key == key, TaxBankAccountMapping.cloud_account_id == payload.cloud_account_id))
    conflict = db.scalar(select(TaxBankAccountMapping).where(TaxBankAccountMapping.entity_id == entity.id,
        TaxBankAccountMapping.book_key == key, TaxBankAccountMapping.bank_account_id == local.id))
    if conflict and conflict.cloud_account_id != payload.cloud_account_id:
        raise AppError("BANK_MAPPING_CONFLICT", "本地账户已映射到其他云端账户", status_code=409)
    if not existing:
        existing = TaxBankAccountMapping(entity_id=entity.id, book_key=key, cloud_account_id=payload.cloud_account_id)
        db.add(existing)
    existing.bank_account_id = local.id
    existing.updated_by = actor.id
    db.flush()
    audit(db, actor, "tax.bank_mapping", existing.id)
    db.commit()
    return {"cloud_id": existing.cloud_account_id, "local_id": existing.bank_account_id}


@router.get("/cloud-finance/bank-reconciliation")
def bank_reconciliation(entity_id: int, period_id: int, bank_id: str = Query(max_length=64),
                        page: int = Query(default=1, ge=1, le=10000), db: Session = Depends(get_db),
                        _: CurrentUser = Depends(require_roles(*READ))):
    entity = entity_check(db, entity_id)
    key = lemon_read.book_fingerprint()
    mapping = db.scalar(select(TaxBankAccountMapping).where(TaxBankAccountMapping.entity_id == entity_id,
        TaxBankAccountMapping.book_key == key, TaxBankAccountMapping.cloud_account_id == bank_id))
    if not mapping:
        raise AppError("BANK_MAPPING_REQUIRED", "请先确认云端与本地银行账户映射", status_code=409)
    local = db.get(BankAccount, mapping.bank_account_id)
    if not local or not local.is_active or local.entity_id != entity_id:
        raise AppError("BANK_INVALID", "本地账户已停用或主体不匹配", status_code=409)
    result = read_report(entity, "bank", period_id, page, bank_id)
    result["rows"] = bank_reconciliation_service.compare(db, entity_id, local, result["rows"])
    return result


@router.get("/historical-backfill/summary")
def historical_backfill_summary(
    entity_id: int = Query(default=1),
    before_period: str = Query(default="2026-06"),
    period_ym: str | None = Query(default=None),
    category: str | None = Query(default=None),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*READ)),
):
    entity_check(db, entity_id)
    return historical_backfill.build_historical_backfill_report(
        db,
        entity_id=entity_id,
        before_period=before_period,
        period_ym=period_ym or None,
        category=category or None,
    )


class BackfillApplyIn(BaseModel):
    entity_id: int = 1
    before_period: str = Field(default="2026-06", min_length=7, max_length=7)


@router.get("/historical-backfill/preview")
def historical_backfill_preview(entity_id: int = Query(default=1),
        before_period: str = Query(default="2026-06"),
        db: Session = Depends(get_db), _: CurrentUser = Depends(require_roles(*READ))):
    entity_check(db, entity_id)
    return historical_backfill.preview_historical_backfill(db, entity_id, before_period)


@router.post("/historical-backfill/apply")
def historical_backfill_apply(
    payload: BackfillApplyIn,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles("owner", "finance_approver")),
):
    entity_check(db, payload.entity_id)
    return historical_backfill.apply_historical_backfill(
        db,
        entity_id=payload.entity_id,
        before_period=payload.before_period,
        actor_user_id=actor.id,
        actor_username=actor.username,
        ip_address=actor.ip_address,
    )


# ---------------------------------------------------------------------------
# Cloud Invoicing (LemonCloud invoice Skill) — formal 5-step pipeline
# ---------------------------------------------------------------------------

class CloudInvoiceTaxResolveRowIn(BaseModel):
    item_name: str = Field(min_length=1, max_length=200)
    spec: str = Field(default="", max_length=100)
    unit: str = Field(default="", max_length=40)
    tax_rate_text: str = Field(default="", max_length=20)
    tax_classification_code: str = Field(default="", max_length=40)


class CloudInvoiceTaxResolveIn(BaseModel):
    entity_id: int = Field(default=1, gt=0)
    rows: list[CloudInvoiceTaxResolveRowIn] = Field(min_length=1, max_length=100)


class CloudInvoiceCatalogItemIn(BaseModel):
    source_key: str = Field(min_length=1, max_length=200)
    item_name: str = Field(min_length=1, max_length=200)
    default_rate: str = Field(default="", max_length=20)
    tax_classification_code: str = Field(default="", max_length=40)
    tax_classification_short_name: str = Field(default="", max_length=100)
    spec: str = Field(default="", max_length=100)
    unit: str = Field(default="", max_length=40)
    usage: str = Field(default="", max_length=200)


class CloudInvoiceCatalogSyncIn(BaseModel):
    entity_id: int = Field(default=1, gt=0)
    items: list[CloudInvoiceCatalogItemIn] = Field(min_length=1, max_length=1000)


class CloudInvoiceLineIn(BaseModel):
    item_name: str = Field(min_length=1, max_length=200)
    item_tax_classification_code: str = Field(min_length=1, max_length=40)
    item_tax_classification_short_name: str = Field(min_length=1, max_length=100)
    spec: str = Field(default="", max_length=100)
    unit: str = Field(default="", max_length=40)
    quantity: float | None = None
    unit_price: float | None = None
    tax_rate_type: int
    amount: str
    tax: str
    amount_include_tax: str


class CloudInvoicePayloadIn(BaseModel):
    sales_order_ids: list[int] = Field(default_factory=list, max_length=200)
    quick_sales_order_id: int | None = Field(default=None, gt=0)
    sales_note: str = Field(default="", max_length=200)
    sales_channel: str = Field(default="", max_length=255)
    entity_id: int = Field(default=1, gt=0)
    invoice_type: Literal[0, 1] = 0
    buyer_type: Literal[1, 2] = 2
    buyer_name: str = Field(min_length=1, max_length=150)
    buyer_tax_id: str = Field(default="", max_length=32)
    customer_id: str = Field(default="", max_length=64)
    contract_no: str = Field(default="", max_length=100)
    receiver_name: str = Field(default="", max_length=60)
    delivery_email: str = Field(default="", max_length=150)
    delivery_phone: str = Field(default="", max_length=40)
    remark: str = Field(default="", max_length=300)
    payee: str = Field(default="", max_length=40)
    reviewer: str = Field(default="", max_length=40)
    issuer: str = Field(default="", max_length=40)
    giving_up_reason: Literal[1, 2] | None = None
    flow_id: str = Field(default="", max_length=128)
    lines: list[CloudInvoiceLineIn] = Field(min_length=1, max_length=100)


class CloudInvoiceSaveDraftIn(CloudInvoicePayloadIn):
    batch_id: str = Field(min_length=1, max_length=128)
    retry: bool = False


class CloudInvoiceIssueIn(CloudInvoicePayloadIn):
    batch_id: str = Field(min_length=1, max_length=128)
    confirmation_text: str = Field(min_length=1, max_length=100)
    idempotency_key: str = Field(default="", max_length=128)
    api_key_last_four: str = Field(default="", max_length=4)


@router.get("/cloud-invoice/status")
def cloud_invoice_status(
    entity_id: int = Query(default=1, gt=0),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*READ)),
):
    entity = entity_check(db, entity_id)
    return lemon_invoice.get_invoice_status(entity)


@router.get("/cloud-invoice/dashboard-summary")
def cloud_invoice_dashboard_summary(
    entity_id: int = Query(default=1, gt=0),
    scope: Literal["month", "quarter", "year"] = Query(default="month"),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*READ)),
):
    entity_check(db, entity_id)
    return lemon_invoice.get_dashboard_summary(
        db, entity_id, scope=scope, date_from=date_from or None, date_to=date_to or None
    )


@router.get("/cloud-invoice/company")
def cloud_invoice_company(
    entity_id: int = Query(default=1, gt=0),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*READ)),
):
    entity = entity_check(db, entity_id)
    return lemon_invoice.fetch_seller_company(entity)


@router.get("/cloud-invoice/customers")
def cloud_invoice_customers(
    entity_id: int = Query(default=1, gt=0),
    keyword: str = Query(..., min_length=1, max_length=100),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*READ)),
):
    entity = entity_check(db, entity_id)
    return lemon_invoice.search_buyers(entity, keyword)


@router.post("/cloud-invoice/tax-items/resolve")
def cloud_invoice_resolve_tax_items(
    payload: CloudInvoiceTaxResolveIn,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*WRITE)),
):
    entity = entity_check(db, payload.entity_id)
    return lemon_invoice.resolve_tax_items(entity, [r.model_dump() for r in payload.rows])


@router.get("/cloud-invoice/items")
def cloud_invoice_items(
    entity_id: int = Query(default=1, gt=0),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*READ)),
):
    entity_check(db, entity_id)
    rows = db.scalars(select(CloudInvoiceItem).where(CloudInvoiceItem.entity_id == entity_id).order_by(CloudInvoiceItem.item_name, CloudInvoiceItem.id)).all()
    return {"items": [{"id": r.id, "source_key": r.source_key, "item_name": r.item_name,
        "default_rate": r.default_rate, "tax_classification_code": r.tax_classification_code,
        "tax_classification_short_name": r.tax_classification_short_name, "spec": r.spec,
        "unit": r.unit, "usage": r.usage} for r in rows], "sync_available": False,
        "sync_note": "当前已注册的柠檬云接口未提供项目目录读取能力；可由获授权客户端提交项目行同步。"}


@router.post("/cloud-invoice/items/sync")
def cloud_invoice_items_sync(
    payload: CloudInvoiceCatalogSyncIn,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*WRITE)),
):
    entity_check(db, payload.entity_id)
    deduped: dict[str, dict] = {}
    for item in payload.items:
        clean = item.model_dump()
        clean["source_key"] = clean["source_key"].strip()
        clean["item_name"] = clean["item_name"].strip()
        for field in (
            "default_rate",
            "tax_classification_code",
            "tax_classification_short_name",
            "spec",
            "unit",
            "usage",
        ):
            clean[field] = clean[field].strip()
        if not clean["source_key"] or not clean["item_name"]:
            raise AppError("INVOICE_ITEM_REQUIRED", "项目来源标识和名称不能为空", status_code=422)
        deduped[clean["source_key"]] = {
            "entity_id": payload.entity_id,
            **clean,
            "source": "authorized_client",
        }
    rows = list(deduped.values())
    statement = pg_insert(CloudInvoiceItem).values(rows)
    statement = statement.on_conflict_do_update(
        constraint="uq_cloud_invoice_item_source",
        set_={
            **{
                key: getattr(statement.excluded, key)
                for key in (
                    "item_name",
                    "default_rate",
                    "tax_classification_code",
                    "tax_classification_short_name",
                    "spec",
                    "unit",
                    "usage",
                    "source",
                )
            },
            "synced_at": func.now(),
        },
    )
    db.execute(statement)
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="tax.cloud_invoice_items.sync",
        resource_type="entity",
        resource_id=payload.entity_id,
        after_snapshot={
            "entity_id": payload.entity_id,
            "submitted": len(payload.items),
            "upserted": len(rows),
            "deduplicated": len(payload.items) - len(rows),
            "source": "authorized_client",
            "source_keys_sample": [row["source_key"] for row in rows[:20]],
        },
        ip_address=actor.ip_address,
    )
    db.commit()
    return {"ok": True, "upserted": len(rows), "source": "authorized_client"}


@router.post("/cloud-invoice/preview")
def cloud_invoice_issue_preview(
    payload: CloudInvoicePayloadIn,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*WRITE)),
):
    entity = entity_check(db, payload.entity_id)
    return lemon_invoice.create_remote_preview(entity, payload.model_dump(), actor, db)


@router.post("/cloud-invoice/save-draft")
def cloud_invoice_save_draft(
    payload: CloudInvoiceSaveDraftIn,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*WRITE)),
):
    entity = entity_check(db, payload.entity_id)
    return lemon_invoice.save_remote_draft(entity, payload.model_dump(), actor, db)


@router.post("/cloud-invoice/issue")
def cloud_invoice_issue(
    payload: CloudInvoiceIssueIn,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles("owner", "finance_approver")),
):
    entity = entity_check(db, payload.entity_id)
    return lemon_invoice.issue_formal_invoice(entity, payload.model_dump(), actor, db)


@router.get("/cloud-invoice/issue-result")
def cloud_invoice_issue_result(
    entity_id: int = Query(default=1, gt=0),
    eiscid: str = Query(default=""),
    invoice_id: str = Query(..., min_length=1, max_length=128),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*READ)),
):
    entity = entity_check(db, entity_id)
    from app.modules.coffee import billing
    result = lemon_invoice.poll_issue_result(entity, eiscid, invoice_id)
    billing.finish(db, _, entity.id, result)
    return result


class ContractMarkInvoicedIn(BaseModel):
    invoice_no: str = Field(default="", max_length=128)
    invoice_id: str = Field(default="", max_length=128)
    amount: str = Field(default="", max_length=64)
    buyer_name: str = Field(default="", max_length=255)


@router.get("/cloud-invoice/contracts")
def cloud_invoice_contracts(
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*READ)),
):
    rows = db.execute(
        select(ExhibitionContract, ExhibitionProject.name.label("project_name"), Party.name.label("party_name"), Party.tax_id.label("party_tax_id"))
        .join(ExhibitionProject, ExhibitionProject.id == ExhibitionContract.project_id)
        .outerjoin(Party, Party.id == ExhibitionContract.party_id)
        .where(ExhibitionContract.direction == "income")
        .order_by(ExhibitionContract.id.desc())
        .limit(200)
    ).all()
    items = []
    for c, project_name, party_name, party_tax_id in rows:
        note = c.note or ""
        items.append(
            {
                "id": c.id,
                "contract_no": c.contract_no,
                "name": c.name,
                "project_id": c.project_id,
                "project_name": project_name or "",
                "party_name": party_name or "",
                "party_tax_id": party_tax_id or "",
                "gross_amount": f"{c.gross_amount:.2f}",
                "status": c.status,
                "invoiced": "[已开票" in note,
                "note": note,
            }
        )
    return {"items": items}


@router.post("/cloud-invoice/contracts/{contract_id}/mark-invoiced")
def cloud_invoice_mark_contract_invoiced(
    contract_id: int,
    payload: ContractMarkInvoicedIn,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*WRITE)),
):
    from datetime import date as _date
    from sqlalchemy import select as _select
    from app.modules.foundation.models import Party as _Party

    contract = db.execute(
        _select(ExhibitionContract).where(ExhibitionContract.id == contract_id).with_for_update()
    ).scalar_one_or_none()
    if not contract:
        raise AppError("CONTRACT_NOT_FOUND", f"未找到合同 #{contract_id}", status_code=404)
    if contract.status in {"terminated", "cancelled"}:
        raise AppError("CONTRACT_CANCELLED", f"合同 {contract.contract_no} 已终止或取消，禁止标记已开票", status_code=409)
    req_buyer = payload.buyer_name.strip()
    if req_buyer and contract.party_id:
        party = db.get(_Party, contract.party_id)
        party_name = (party.name or "").strip() if party else ""
        if party_name and party_name != req_buyer:
            raise AppError(
                "CONTRACT_BUYER_MISMATCH",
                f"购方「{req_buyer}」与合同往来单位「{party_name}」不一致，拒绝标记已开票",
                status_code=409,
            )
    ref = (payload.invoice_no or payload.invoice_id or "").strip() or "云发票"
    import re as _re
    amt_str = (payload.amount or "").strip()
    marked_amt: Decimal | None = None
    if amt_str:
        try:
            marked_amt = Decimal(amt_str.replace(",", "")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        except Exception:
            raise AppError("INVALID_INVOICE_AMOUNT", f"开票金额格式无效: {amt_str}", status_code=422)
        if marked_amt <= Decimal("0"):
            raise AppError("INVALID_INVOICE_AMOUNT", "开票金额必须大于 0", status_code=422)

    note = contract.note or ""
    exact_prefix = f"[已开票 {ref} |"
    if exact_prefix not in note:
        if marked_amt is not None and contract.gross_amount is not None and Decimal(contract.gross_amount) > Decimal("0"):
            prev_total = sum(
                (Decimal(m) for m in _re.findall(r"\[已开票\s+[^\]]*?\|\s*¥([0-9]+(?:\.[0-9]{1,2})?)", note)),
                Decimal("0"),
            )
            if prev_total + marked_amt > Decimal(contract.gross_amount):
                raise AppError(
                    "CONTRACT_INVOICE_AMOUNT_EXCEEDED",
                    f"合同累计标记开票金额 ¥{prev_total + marked_amt:.2f} 超过合同总额 ¥{Decimal(contract.gross_amount):.2f}",
                    status_code=409,
                )
        tag = (
            f"[已开票 {ref} | ¥{marked_amt:.2f} | {_date.today().isoformat()}]"
            if marked_amt is not None
            else f"[已开票 {ref} | {_date.today().isoformat()}]"
        )
        contract.note = f"{note}\n{tag}".strip() if note else tag
        write_audit_log(
            db,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="contract_mark_invoiced",
            resource_type="exhibition_contract",
            resource_id=contract.id,
            before_snapshot={"note": note},
            after_snapshot={
                "note": contract.note,
                "invoice_no": payload.invoice_no,
                "invoice_id": payload.invoice_id,
                "buyer_name": req_buyer,
            },
            ip_address=actor.ip_address,
        )
        db.commit()
    return {
        "ok": True,
        "contract_id": contract.id,
        "contract_no": contract.contract_no,
        "name": contract.name,
        "invoiced": True,
        "note": contract.note,
    }
