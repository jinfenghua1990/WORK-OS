from decimal import Decimal
from sqlalchemy import select, func
from app.core.errors import AppError
from app.modules.treasury.models import Invoice, InvoiceLine, TaxUnbilledCohort, TaxUnbilledOffset, TaxReconciliationPeriod, TaxSupplementLink

def link_supplement(db, invoice_id, cohort_id, reconciliation_id, sales_reference, amount, actor, sales_order_id=None):
    invoice = db.scalar(select(Invoice).where(Invoice.id == invoice_id).with_for_update())
    cohort = db.scalar(select(TaxUnbilledCohort).where(TaxUnbilledCohort.id == cohort_id).with_for_update())
    recon = db.get(TaxReconciliationPeriod, reconciliation_id)
    def fail(message):
        raise AppError("INVALID_SUPPLEMENT_LINK", message, status_code=409)
    if not invoice or not cohort or not recon:
        fail("Invoice, cohort or declaration not found")
    if invoice.entity_id != cohort.entity_id or recon.entity_id != cohort.entity_id:
        fail("Entity mismatch")
    if invoice.direction != "output" or invoice.is_red or invoice.tax_status == "void" or recon.status != "confirmed":
        fail("A valid blue output invoice and confirmed declaration are required")
    if invoice.currency_code != "CNY" or recon.tax_rate != cohort.tax_rate:
        fail("Currency or tax rate mismatch")
    if sales_order_id is not None:
        from app.modules.coffee.models import SalesOrderLedger
        order = db.get(SalesOrderLedger, sales_order_id)
        if not order or order.entity_id != invoice.entity_id:
            fail("Sales order not found for entity")
        sales_reference = order.order_no
    if not sales_reference.strip() or len(sales_reference) > 128 or amount <= 0 or amount != amount.quantize(Decimal("0.01")):
        fail("Valid sales reference and positive two-decimal amount required")
    offset = db.scalar(select(func.coalesce(func.sum(TaxUnbilledOffset.offset_amount), 0)).where(
        TaxUnbilledOffset.cohort_id == cohort_id, TaxUnbilledOffset.reconciliation_period_id == reconciliation_id))
    used = db.scalar(select(func.coalesce(func.sum(TaxSupplementLink.amount), 0)).where(
        TaxSupplementLink.cohort_id == cohort_id, TaxSupplementLink.reconciliation_period_id == reconciliation_id))
    if amount + used > offset:
        fail("Amount exceeds confirmed offset")
    capacity = db.scalar(select(func.coalesce(func.sum(InvoiceLine.amount_excl_tax), 0)).where(
        InvoiceLine.invoice_id == invoice_id, InvoiceLine.tax_rate == cohort.tax_rate))
    allocated = db.scalar(select(func.coalesce(func.sum(TaxSupplementLink.amount), 0)).where(
        TaxSupplementLink.invoice_id == invoice_id, TaxSupplementLink.cohort_id.in_(
            select(TaxUnbilledCohort.id).where(TaxUnbilledCohort.tax_rate == cohort.tax_rate))))
    if amount + allocated > capacity:
        fail("Amount exceeds invoice amount at this rate")
    duplicate = db.scalar(select(TaxSupplementLink.id).where(TaxSupplementLink.invoice_id == invoice_id,
        TaxSupplementLink.cohort_id == cohort_id, TaxSupplementLink.sales_reference == sales_reference.strip()))
    if duplicate:
        fail("Link already exists")
    link = TaxSupplementLink(invoice_id=invoice_id, cohort_id=cohort_id, reconciliation_period_id=reconciliation_id,
        sales_reference=sales_reference.strip(), sales_order_id=sales_order_id, amount=amount, created_by=actor.id)
    db.add(link)
    db.flush()
    from app.modules.foundation.service import write_audit_log
    write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username, action="tax.supplement.link",
        resource_type="tax_supplement_link", resource_id=link.id, after_snapshot={"invoice_id":invoice_id,
        "cohort_id":cohort_id,"amount":str(amount),"sales_reference":sales_reference}, ip_address=actor.ip_address)
    db.commit()
    return link
