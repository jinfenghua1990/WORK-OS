"""Read-only bridge for the company using the 2026-09 Lemon archive."""
from decimal import Decimal
from sqlalchemy import select
from app.core.errors import AppError
from .models import Account, AccountingPeriod, JournalEntry

START = "2026-10"


def enabled(db, entity_id):
    return entity_id == 1 and bool(db.scalar(select(AccountingPeriod.id).where(
        AccountingPeriod.entity_id == entity_id, AccountingPeriod.period_ym == START,
        AccountingPeriod.is_opening.is_(True))))


def check_period(db, entity_id, period):
    if period < START and enabled(db, entity_id):
        raise AppError("ARCHIVED_PERIOD", "柠檬云历史期间只读，请从2026年10月开始做账", status_code=409)


def archive_rows(db, entity_id, period):
    if not enabled(db, entity_id):
        return None
    from .historical import HistoricalVoucher
    if db.scalar(select(JournalEntry.id).where(
            JournalEntry.entity_id == entity_id, JournalEntry.period_ym == START,
            JournalEntry.source_type == "opening_balance",
            JournalEntry.status.in_(("posted", "reversed"))).limit(1)):
        raise AppError("OPENING_CONFLICT", "已有正式期初凭证，请核对承接方式", status_code=409)
    accounts = dict(db.execute(select(Account.code, Account.id)).all())
    vouchers = db.scalars(select(HistoricalVoucher).where(
        HistoricalVoucher.entity_id == entity_id, HistoricalVoucher.period_ym < START
    ).order_by(HistoricalVoucher.voucher_date, HistoricalVoucher.id)).all()
    from .historical_trial import HistoricalTrialBalance
    from collections import defaultdict
    trial = db.scalar(select(HistoricalTrialBalance).where(
        HistoricalTrialBalance.entity_id == entity_id,
        HistoricalTrialBalance.period_ym == "2026-09"))
    if not vouchers or not trial or not trial.rows:
        raise AppError("ARCHIVE_CHANGED", "缺少归档或期末余额表", status_code=409)
    balances = defaultdict(Decimal)
    rows = []
    for v in vouchers:
        if v.period_ym > period:
            continue
        for line in v.lines:
            code = str(line["subject_code"]).strip()
            if code not in accounts:
                raise AppError("ARCHIVE_ACCOUNT", f"缺少历史科目 {code}", status_code=409)
            rows.append((-v.id, v.voucher_no, v.voucher_date, v.period_ym, "lemon_archive",
                         line.get("memo") or "", accounts[code], Decimal(str(line.get("debit") or 0)),
                         Decimal(str(line.get("credit") or 0))))
            balances[code] += rows[-1][-2] - rows[-1][-1]
    if period >= START:
        for item in trial.rows:
            code = str(item.get("科目编码") or "").strip()
            if not code.isdigit() or code == "0":
                continue
            net = sum(v for k, v in balances.items() if k.startswith(code))
            expected = Decimal(str(item.get("期末余额-借方") or 0).replace(",", "")) - Decimal(
                str(item.get("期末余额-贷方") or 0).replace(",", ""))
            if net != expected:
                raise AppError("ARCHIVE_CHANGED", f"历史余额与期初不符 {code}", status_code=409)
    return rows


def archived_condition(model):
    return (model.entity_id == 1) & (model.period_ym < START) & select(
        AccountingPeriod.id).where(AccountingPeriod.entity_id == 1,
        AccountingPeriod.period_ym == START, AccountingPeriod.is_opening.is_(True)).exists()



def archived_journals(db, period=None, limit=100, voucher_id=None):
    """Negative view IDs never target writable journal rows."""
    from .historical import HistoricalVoucher as V
    from .schemas import JournalEntryOut, JournalLineOut
    stmt = select(V).where(V.entity_id == 1, V.period_ym < START)
    if period:
        stmt = stmt.where(V.period_ym == period)
    if voucher_id is not None:
        stmt = stmt.where(V.id == voucher_id)
    accounts = {a.code: a for a in db.scalars(select(Account))}
    results = []
    for v in db.scalars(stmt.order_by(V.voucher_date.desc(), V.id.desc()).limit(limit)):
        lines = []
        for i, line in enumerate(v.lines, 1):
            code = str(line["subject_code"]).strip()
            if code not in accounts:
                raise AppError("ARCHIVE_ACCOUNT", f"缺少历史科目 {code}", status_code=409)
            dr, cr = str(line.get("debit") or 0), str(line.get("credit") or 0)
            lines.append(JournalLineOut(
                id=-(v.id * 1000000 + i), line_no=i, account_id=accounts[code].id,
                account_code=code, account_name=(line.get("subject_name") or accounts[code].name).removeprefix(code).strip(),
                memo=line.get("memo") or "", currency_code="CNY", orig_debit=dr, orig_credit=cr,
                exchange_rate="1", base_debit=dr, base_credit=cr, rate_date=None, rate_source=None,
                business_line_id=None, project_id=None, party_id=None))
        results.append(JournalEntryOut(
            id=-v.id, entry_no=v.voucher_no, entity_id=v.entity_id, entry_date=v.voucher_date,
            period_ym=v.period_ym, entry_type="manual", source_type="lemon_archive",
            source_id=str(v.id), description="柠檬云归档（只读） " + "、".join(dict.fromkeys(
                line.memo for line in lines if line.memo)), idempotency_key=None,
            status="posted", total_base_debit=str(v.debit), total_base_credit=str(v.credit),
            evidence_file_id=v.evidence_file_id, reversed_by_entry_id=None, reverses_entry_id=None,
            created_by=v.created_by, created_at=v.created_at, posted_by=None, posted_at=None, lines=lines))
    return results
