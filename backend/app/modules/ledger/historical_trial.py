"""Source-backed historical trial balances for comparison, never posted journals."""
from datetime import datetime
from decimal import Decimal, InvalidOperation
import re
from collections import Counter

from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, String, UniqueConstraint, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column
from app.core.database import Base, get_db
from app.core.errors import AppError
from app.modules.foundation.deps import CurrentUser, require_roles
from .historical import READ

router = APIRouter(prefix='/api/v1/ledger/historical/trial-balances', tags=['historical-ledger'])


class HistoricalTrialBalance(Base):
    __tablename__ = 'historical_trial_balances'
    __table_args__ = (UniqueConstraint('entity_id','period_ym',name='uq_historical_trial_entity_period'),)
    id: Mapped[int] = mapped_column(BigInteger,Identity(always=True),primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey('entities.id'),nullable=False)
    period_ym: Mapped[str] = mapped_column(String(7),nullable=False)
    rows: Mapped[list] = mapped_column(JSONB,nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64),nullable=False)
    source_object_key: Mapped[str] = mapped_column(String(200),nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),server_default=func.now())


@router.get('')
def trial_balances(entity_id: int, period: str | None = None,
                  _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    if period and not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])',period):
        raise AppError('PERIOD_INVALID','期间格式无效',status_code=422)
    query=select(HistoricalTrialBalance).where(HistoricalTrialBalance.entity_id==entity_id)
    if period: query=query.where(HistoricalTrialBalance.period_ym==period)
    records=db.scalars(query.order_by(HistoricalTrialBalance.period_ym.desc())).all()
    return [{'period':r.period_ym,'rows':r.rows,'source_sha256':r.source_sha256} for r in records]


def trial_continuity(periods):
    """Compare each opening balance to the preceding month's closing balance."""
    def money(v):
        return Decimal(str(v or 0).replace(",", ""))
    def month_number(ym):
        year, month = map(int, ym.split("-"))
        return year * 12 + month
    ordered = sorted(periods, key=lambda p:p.period_ym)
    result, previous, prev_period = [], {}, None
    for period in ordered:
        consecutive = prev_period is not None and month_number(period.period_ym) == month_number(prev_period) + 1
        current = {}
        for row in period.rows:
            code = str(row.get("科目编码") or "")
            if not code:
                continue
            opening = money(row.get("期初余额-借方")) - money(row.get("期初余额-贷方"))
            closing = money(row.get("期末余额-借方")) - money(row.get("期末余额-贷方"))
            movement = money(row.get("本期发生-借方")) - money(row.get("本期发生-贷方"))
            current[code] = closing
            if not consecutive or code not in previous:
                status, difference = "缺少上期对照", None
            else:
                difference = opening - previous[code]
                status = "一致" if difference == 0 else "跨期差异"
            rollforward = opening + movement - closing
            result.append({"period":period.period_ym, "previous_period":prev_period if consecutive else None,
                "code":code, "name":row.get("科目名称", ""), "opening":str(opening),
                "previous_closing":str(previous[code]) if consecutive and code in previous else None,
                "difference":str(difference) if difference is not None else None,
                "rollforward_difference":str(rollforward), "status":status})
        previous, prev_period = current, period.period_ym
    return sorted(result, key=lambda r:(r["period"],r["code"]), reverse=True)


@router.get("/continuity")
def historical_trial_continuity(entity_id: int, issues_only: bool = True, offset: int = 0, limit: int = 50,
        _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    if offset < 0 or not 1 <= limit <= 200:
        raise AppError("PAGE_INVALID", "分页参数无效", status_code=422)
    periods = db.scalars(select(HistoricalTrialBalance).where(
        HistoricalTrialBalance.entity_id == entity_id, HistoricalTrialBalance.period_ym < "2026-10")).all()
    rows = trial_continuity(periods)
    summary = dict(Counter(r["status"] for r in rows))
    rollforward_issues = sum(Decimal(r["rollforward_difference"]) != 0 for r in rows)
    if issues_only:
        rows = [r for r in rows if r["status"] != "一致" or Decimal(r["rollforward_difference"]) != 0]
    return {"total":len(rows), "summary":summary, "rollforward_issues":rollforward_issues,
            "rows":rows[offset:offset+limit]}


def same_subject_name(source_name, local_name, code):
    from .historical_classification import normalized_subject
    if normalized_subject(source_name, code) == normalized_subject(local_name, code):
        return True
    # Trial exports may contain only the leaf name while local names contain the full path.
    source = str(source_name or "").strip()
    local = str(local_name or "").strip()
    if not source or re.search(r"[-－—]", source):
        return False
    parts = re.split(r"[-－—]", local)
    return len(parts) > 1 and normalized_subject(parts[-1], code) == normalized_subject(source, code)


def cutover_opening_preview(period, accounts):
    """Derive direct balances from inclusive source totals, flagging non-leaf residuals."""
    def money(v):
        return Decimal(str(v or 0).replace(",", ""))
    source = {str(r["科目编码"]):r for r in period.rows if r.get("科目编码")}
    if len(source) != sum(bool(r.get("科目编码")) for r in period.rows):
        raise AppError("DUPLICATE_SUBJECT", "来源科目编码重复", status_code=409)
    local = {a.code:a for a in accounts}
    child_totals = {code:Decimal(0) for code in source}
    balances = {code:money(r.get("期末余额-借方"))-money(r.get("期末余额-贷方")) for code,r in source.items()}
    for code, balance in balances.items():
        parents = [p for p in source if p != code and code.startswith(p)]
        if parents:
            child_totals[max(parents,key=len)] += balance
    parents_with_children = {a.parent_code for a in accounts if a.parent_code and a.is_active}
    lines, issues = [], []
    for code, row in sorted(source.items()):
        residual = balances[code] - child_totals[code]
        if not residual:
            continue
        account = local.get(code)
        name = str(row.get("科目名称") or "")
        reason = ("本地科目缺失或停用" if not account or not account.is_active else
                  "科目名称不一致" if not same_subject_name(name,account.name,code) else
                  "上级科目余额待拆分" if code in parents_with_children else "")
        if reason:
            issues.append({"code":code,"name":name,"local_name":account.name if account else None,
                           "balance":str(residual),"reason":reason})
            continue
        lines.append({"account_id":account.id,"code":code,"name":account.name,
            "debit":str(max(residual,Decimal(0))), "credit":str(max(-residual,Decimal(0))),
            "requires_dimensions":bool(account.requires_party or account.requires_business_line or account.requires_project)})
    debit = sum((Decimal(r["debit"]) for r in lines), Decimal(0))
    credit = sum((Decimal(r["credit"]) for r in lines), Decimal(0))
    return {"source_period":period.period_ym,"lines":lines,"issues":issues,"debit":str(debit),
        "credit":str(credit),"balanced":debit == credit,"posting_allowed":False}


@router.get("/opening-preview")
def historical_opening_preview(entity_id: int, _: CurrentUser = Depends(require_roles(*READ)),
                               db: Session = Depends(get_db)):
    from .models import Account
    period = db.scalar(select(HistoricalTrialBalance).where(HistoricalTrialBalance.entity_id == entity_id,
        HistoricalTrialBalance.period_ym == "2026-09"))
    if not period:
        raise AppError("SOURCE_PERIOD_MISSING", "缺少2026年9月余额表", status_code=404)
    return cutover_opening_preview(period, db.scalars(select(Account)).all())


def payable_opening_split(data, expected_net, parties):
    """Validate the supplier split against the source closing balance."""
    from .historical_auxiliary import party_candidates
    if data.get("period") != "2026-09" or data.get("subject_code") != "2202" or data.get("source") != "lemon_acc_auxiliary_trial":
        raise AppError("INVALID_AUXILIARY", "辅助余额来源或期间无效", status_code=422)
    def money(v):
        value = Decimal(str(v))
        if not value.is_finite() or value < 0 or value.as_tuple().exponent < -4:
            raise ValueError()
        return value
    lines, seen = [], set()
    try:
        for row in data["lines"]:
            code, source_id = str(row["source_code"]), row["source_id"]
            debit, credit = money(row["debit"]), money(row["credit"])
            if not row.get("master_match") or not source_id or code in seen or (debit and credit):
                raise ValueError()
            seen.add(code)
            candidates = party_candidates({"name":row["name"], "tax_id":row.get("tax_id") or ""}, parties)
            lines.append({**row, "party_candidates":candidates})
        net = sum((money(r["debit"])-money(r["credit"]) for r in lines), Decimal(0))
        totals = data.get("source_totals", [])
        if len(totals) != 1 or net != Decimal(totals[0]) or net != expected_net:
            raise ValueError()
    except (KeyError, ValueError, TypeError, InvalidOperation) as exc:
        raise AppError("AUXILIARY_MISMATCH", "供应商余额明细与科目余额不一致或格式无效", status_code=422) from exc
    return {"lines":lines,"net":str(net),"matches_total":True,"posting_allowed":False}


@router.post("/opening-payable-preview")
async def opening_payable_preview(entity_id: int = Form(...), file: UploadFile = File(...),
        _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    import json
    from app.modules.foundation.models import Entity, Party
    from app.modules.evidence.router import read_evidence_upload
    entity = db.get(Entity, entity_id)
    if not entity:
        raise AppError("ENTITY_NOT_FOUND", "主体不存在", status_code=404)
    try:
        data = json.loads(await read_evidence_upload(file))
        if data.get("account") != entity.name:
            raise ValueError()
    except (ValueError, TypeError, AttributeError) as exc:
        raise AppError("INVALID_AUXILIARY", "辅助余额主体或格式无效", status_code=422) from exc
    opening = historical_opening_preview(entity_id, None, db)
    lines = [r for r in opening["lines"] if r["code"] == "2202"]
    if len(lines) != 1:
        raise AppError("PAYABLE_BALANCE_MISSING", "应付账款余额待核对", status_code=409)
    expected = Decimal(lines[0]["debit"]) - Decimal(lines[0]["credit"])
    parties = db.scalars(select(Party).where(Party.is_active.is_(True),
        (Party.entity_id == entity_id) | Party.entity_id.is_(None))).all()
    return payable_opening_split(data, expected, parties)

@router.get("/statements/{period_ym}/{kind}")
def archived_statement(period_ym: str, kind: str, entity_id: int,
                       _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    import hashlib
    import json
    from sqlalchemy import text
    row = db.execute(text("""SELECT payload, sha256 FROM public.historical_lemon_statements
        WHERE entity_id=:entity AND period_ym=:month AND kind=:kind"""),
        dict(entity=entity_id, month=period_ym, kind=kind)).first()
    if not row:
        raise AppError("NO_ARCHIVED_STATEMENT", "该期间没有柠檬云原表", status_code=404)
    raw = bytes(row.payload)
    if hashlib.sha256(raw).hexdigest() != row.sha256:
        raise AppError("ARCHIVE_CHANGED", "原表完整性校验失败", status_code=409)
    return json.loads(raw)["displayRows"]
