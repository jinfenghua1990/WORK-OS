"""Read-only evidence for individual invoices, separate from journal posting."""
from sqlalchemy import select

from app.modules.foundation.models import AuditLog

ACTION = "historical.invoice.evidence_review"


def fingerprint(invoice):
    return {
        "entity_id": invoice.entity_id,
        "direction": invoice.direction,
        "number": invoice.invoice_no,
        "date": str(invoice.issue_date),
        "total": str(invoice.total_amount.normalize()),
        "tax": str(invoice.tax_amount.normalize()),
        "counterparty": invoice.counterparty_name,
        "original": invoice.original_invoice_no,
    }


def reviews_for_page(db, invoices):
    by_id = {str(i.id): i for i in invoices if not i.journal_entry_id and i.tax_status != "void"}
    if not by_id:
        return {}
    events = db.execute(
        select(AuditLog.resource_id, AuditLog.after_snapshot)
        .where(AuditLog.action == ACTION, AuditLog.resource_type == "invoice",
               AuditLog.resource_id.in_(by_id))
        .order_by(AuditLog.resource_id, AuditLog.id.desc())
    )
    result = {}
    for key, event in events:
        inv = by_id.pop(key, None)
        if inv is None:
            continue
        if event and event.get("invoice") == fingerprint(inv) and event.get("label"):
            result[inv.id] = {k: event.get(k) for k in ("label", "reference", "note", "offset")}
    return result
