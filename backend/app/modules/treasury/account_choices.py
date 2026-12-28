"""Read the latest explicit account decision per source from immutable audit events."""
from sqlalchemy import and_, or_, select, text
from app.modules.foundation.models import AuditLog
from app.modules.foundation.service import write_audit_log
from app.modules.ledger.models import Account
from app.core.errors import AppError
from .models import Invoice, BankTransaction

ACTION = "treasury.account_choice"


def choices(db, kind, ids):
    if not ids:
        return {}
    rows = db.execute(select(AuditLog.resource_id, AuditLog.after_snapshot)
        .where(AuditLog.action == ACTION, AuditLog.resource_type == kind,
               AuditLog.resource_id.in_([str(x) for x in ids]))
        .distinct(AuditLog.resource_id).order_by(AuditLog.resource_id, AuditLog.id.desc()))
    return {int(key): data["account_id"] for key, data in rows}


def choices_many(db, ids_by_kind):
    """Batch explicit account choices for multiple resource kinds in one round trip."""
    result = {kind: {} for kind in ids_by_kind}
    filters = []
    for kind, ids in ids_by_kind.items():
        clean = sorted({str(x) for x in ids})
        if clean:
            filters.append(and_(AuditLog.resource_type == kind, AuditLog.resource_id.in_(clean)))
    if not filters:
        return result
    rows = db.execute(
        select(AuditLog.resource_type, AuditLog.resource_id, AuditLog.after_snapshot)
        .where(AuditLog.action == ACTION, or_(*filters))
        .distinct(AuditLog.resource_type, AuditLog.resource_id)
        .order_by(AuditLog.resource_type, AuditLog.resource_id, AuditLog.id.desc())
    )
    for kind, key, data in rows:
        result.setdefault(kind, {})[int(key)] = data["account_id"]
    return result


def save_choices(db, kind, ids, aid, actor):
    from app.modules.ledger.monthly_bookkeeper import has_invoice_account_column
    model = Invoice if kind == "invoice" else BankTransaction
    rows = db.scalars(select(model).where(model.id.in_(ids)).order_by(model.id).with_for_update()).all()
    if not 1 <= len(ids) <= 500 or len(rows) != len(ids) or len({r.entity_id for r in rows}) != 1:
        raise AppError("INVALID_SELECTION", "请选择同一主体的有效单据，最多500条", status_code=422)
    from app.modules.ledger.archive_cutover import START, enabled
    archived = enabled(db, rows[0].entity_id) if any(r.period_ym < START for r in rows) else False
    live = [r for r in rows if not (archived and r.period_ym < START)]
    if (kind == "invoice" and any(r.tax_status == "void" for r in rows)) or any(
            r.journal_entry_id or (kind == "bank" and r.claim_status != "unclaimed") for r in live):
        raise AppError("SOURCE_LOCKED", "包含已关联凭证、已处理或作废单据，本次未修改", status_code=409)
    if kind == "invoice" and live:
        from app.modules.ledger.historical_subject_snapshot import guard_posted_invoice_refs
        guard_posted_invoice_refs(db, live)
    acc = db.get(Account, aid) if aid is not None else None
    if aid is not None and (not acc or not acc.is_active or db.scalar(select(Account.id).where(
            Account.parent_code == acc.code).limit(1)) or kind == "bank" and acc.code.startswith("1002")):
        raise AppError("ACCOUNT_INVALID", "请选择有效末级科目，银行内部转账请使用专用流程", status_code=422)
    if acc and kind == "invoice":
        for row in rows:
            validate_invoice_account(row.direction, acc.code, acc.category)
    if kind == "invoice" and live and has_invoice_account_column(db):
        db.execute(text("UPDATE invoices SET accounting_account_id=:aid,updated_at=now() WHERE id=ANY(:ids)"),
                   {"aid":aid,"ids":[r.id for r in live]})
    for row in rows:
        write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username, action=ACTION,
            resource_type=kind, resource_id=row.id, after_snapshot={"account_id":aid,"entity_id":row.entity_id},
            ip_address=actor.ip_address, flush=False)
    result = {"id":ids[0],"updated":len(rows),"accounting_account_id":aid,
              "accounting_account_code":acc.code if acc else None,"accounting_account_name":acc.name if acc else None}
    db.commit()
    return result

def validate_invoice_account(direction, code, category):
    allowed = {"revenue"} if direction == "output" else {"asset", "cost", "expense"}
    if category not in allowed or code.startswith(("1001", "1002")):
        raise AppError("ACCOUNT_DIRECTION", "销项请选择收入科目，进项请选择非现金银行类资产、成本或费用科目", status_code=422)
