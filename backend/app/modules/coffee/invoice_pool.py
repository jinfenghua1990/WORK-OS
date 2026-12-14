"""Coffee invoice pool reads/writes use only finance's active business allocation.

The procurement link remains the single source of truth for claimed amounts.
"""
from decimal import Decimal

from sqlalchemy import and_, func, select

from app.modules.business_bridge.models import alloc
from app.modules.foundation.models import BusinessLine
from app.modules.treasury.models import Invoice
from .models import CoffeePurchaseFinanceLink, PurchaseSource


def coffee_lines():
    return select(BusinessLine.id).where(BusinessLine.code == "coffee")


def coffee_invoice_cap(db, invoice):
    """Allocated gross value, net of coffee red allocations and whole-invoice offsets."""
    if invoice.direction != "input" or invoice.tax_status == "void" or invoice.is_red or invoice.currency_code != "CNY":
        return Decimal("0")
    assigned = db.scalar(select(func.sum(alloc.c.net + alloc.c.tax)).where(
        alloc.c.invoice_id == invoice.id, alloc.c.active.is_(True),
        alloc.c.business_line_id.in_(coffee_lines()))) or Decimal("0")
    red_total = db.scalar(select(func.sum(func.abs(Invoice.total_amount))).where(
        Invoice.original_invoice_id == invoice.id, Invoice.is_red.is_(True), Invoice.tax_status != "void")) or Decimal("0")
    red_coffee = db.scalar(select(func.sum(func.abs(alloc.c.net + alloc.c.tax)))
        .select_from(alloc.join(Invoice, Invoice.id == alloc.c.invoice_id))
        .where(Invoice.original_invoice_id == invoice.id, Invoice.is_red.is_(True),
               Invoice.tax_status != "void", alloc.c.active.is_(True),
               alloc.c.business_line_id.in_(coffee_lines()))) or Decimal("0")
    return max(Decimal("0"), min(assigned - red_coffee, abs(invoice.total_amount) - red_total))


def coffee_cap_expression():
    """Correlated SQL equivalent for pool filters; outer tables are alloc and Invoice."""
    red = Invoice.__table__.alias("coffee_red_invoice")
    red_alloc = alloc.alias("coffee_red_alloc")
    total_red = select(func.coalesce(func.sum(func.abs(red.c.total_amount)), 0)).where(
        red.c.original_invoice_id == Invoice.id, red.c.is_red.is_(True), red.c.tax_status != "void"
    ).correlate(Invoice).scalar_subquery()
    coffee_red = select(func.coalesce(func.sum(func.abs(red_alloc.c.net + red_alloc.c.tax)), 0)).select_from(
        red_alloc.join(red, red.c.id == red_alloc.c.invoice_id)).where(
        red.c.original_invoice_id == Invoice.id, red.c.is_red.is_(True), red.c.tax_status != "void",
        red_alloc.c.active.is_(True), red_alloc.c.business_line_id == alloc.c.business_line_id
    ).correlate(Invoice, alloc).scalar_subquery()
    return func.greatest(0, func.least(alloc.c.net + alloc.c.tax - coffee_red, func.abs(Invoice.total_amount) - total_red))


def coffee_used_expression():
    link = CoffeePurchaseFinanceLink
    return select(func.coalesce(func.sum(link.linked_amount), 0)).where(
        link.target_id == Invoice.id, link.entity_id == Invoice.entity_id,
        link.link_kind == "invoice", link.status == "active"
    ).correlate(Invoice).scalar_subquery()


def coffee_requires_claim():
    return and_(Invoice.direction == "input", alloc.c.business_line_id.in_(coffee_lines()),
                Invoice.is_red.is_(False), Invoice.tax_status != "void", Invoice.currency_code == "CNY",
                coffee_cap_expression() > 0)


def coffee_pool_view(db, invoice):
    pairs = db.execute(select(CoffeePurchaseFinanceLink, PurchaseSource).join(
        PurchaseSource, PurchaseSource.id == CoffeePurchaseFinanceLink.purchase_source_id).where(
        CoffeePurchaseFinanceLink.target_id == invoice.id, CoffeePurchaseFinanceLink.link_kind == "invoice",
        CoffeePurchaseFinanceLink.entity_id == invoice.entity_id,
        CoffeePurchaseFinanceLink.status == "active").order_by(CoffeePurchaseFinanceLink.id)).all()
    cap = coffee_invoice_cap(db, invoice)
    used = sum((link.linked_amount or Decimal("0") for link, _ in pairs), Decimal("0"))
    available = max(Decimal("0"), cap - used)
    if invoice.is_red and invoice.original_invoice_id is None:
        status = "blocked_red"
    elif cap <= 0:
        status = "not_required"
    elif available > 0:
        status = "unclaimed"
    else:
        status = "claimed"
    return {"claim_status": status, "coffee_allocated_amount": str(cap),
            "coffee_linked_amount": str(used), "coffee_available_amount": str(available),
            "coffee_purchase_links": [{"link_id": link.id, "source_id": source.id,
                "order_no": source.platform_order_no, "platform_code": source.platform_code,
                "amount": str(link.linked_amount or Decimal("0"))} for link, source in pairs]}
