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


def _coffee_cap_subqueries():
    red = Invoice.__table__.alias("cap_batch_red_inv")
    red_alloc = alloc.alias("cap_batch_red_alloc")
    assigned_sq = (
        select(func.coalesce(func.sum(alloc.c.net + alloc.c.tax), 0))
        .where(
            alloc.c.invoice_id == Invoice.id,
            alloc.c.active.is_(True),
            alloc.c.business_line_id.in_(coffee_lines()),
        )
        .correlate(Invoice)
        .scalar_subquery()
    )
    red_total_sq = (
        select(func.coalesce(func.sum(func.abs(red.c.total_amount)), 0))
        .where(
            red.c.original_invoice_id == Invoice.id,
            red.c.is_red.is_(True),
            red.c.tax_status != "void",
        )
        .correlate(Invoice)
        .scalar_subquery()
    )
    red_coffee_sq = (
        select(func.coalesce(func.sum(func.abs(red_alloc.c.net + red_alloc.c.tax)), 0))
        .select_from(red_alloc.join(red, red.c.id == red_alloc.c.invoice_id))
        .where(
            red.c.original_invoice_id == Invoice.id,
            red.c.is_red.is_(True),
            red.c.tax_status != "void",
            red_alloc.c.active.is_(True),
            red_alloc.c.business_line_id.in_(coffee_lines()),
        )
        .correlate(Invoice)
        .scalar_subquery()
    )
    return assigned_sq, red_total_sq, red_coffee_sq


def _coffee_cap_value(inv, assigned, red_total, red_coffee) -> Decimal:
    if inv.direction != "input" or inv.tax_status == "void" or inv.is_red or inv.currency_code != "CNY":
        return Decimal("0")
    return max(
        Decimal("0"),
        min(
            Decimal(assigned or 0) - Decimal(red_coffee or 0),
            abs(Decimal(inv.total_amount)) - Decimal(red_total or 0),
        ),
    )


def coffee_invoice_caps_batch(db, invoices) -> dict[int, Decimal]:
    """Batch-compute coffee allocated gross caps for N invoices in 1 SQL round-trip."""
    out: dict[int, Decimal] = {}
    eligible: dict[int, Invoice] = {}
    for inv in invoices:
        if inv.direction != "input" or inv.tax_status == "void" or inv.is_red or inv.currency_code != "CNY":
            out[inv.id] = Decimal("0")
        else:
            eligible[inv.id] = inv
    if not eligible:
        return out

    assigned_sq, red_total_sq, red_coffee_sq = _coffee_cap_subqueries()
    for iid, assigned, red_total, red_coffee in db.execute(
        select(Invoice.id, assigned_sq, red_total_sq, red_coffee_sq).where(Invoice.id.in_(list(eligible.keys())))
    ).all():
        iid = int(iid)
        out[iid] = _coffee_cap_value(eligible[iid], assigned, red_total, red_coffee)
    for iid in eligible:
        out.setdefault(iid, Decimal("0"))
    return out


def load_invoices_with_caps(db, invoice_ids, *, exclude_source_id=None):
    """Load invoices with their coffee caps and active-link usage in one SQL round-trip."""
    ids = {int(i) for i in invoice_ids if i is not None}
    if not ids:
        return {}, {}, {}
    assigned_sq, red_total_sq, red_coffee_sq = _coffee_cap_subqueries()
    used_sq = (
        select(func.coalesce(func.sum(CoffeePurchaseFinanceLink.linked_amount), 0))
        .where(
            CoffeePurchaseFinanceLink.link_kind == "invoice",
            CoffeePurchaseFinanceLink.target_id == Invoice.id,
            CoffeePurchaseFinanceLink.status == "active",
        )
    )
    if exclude_source_id is not None:
        used_sq = used_sq.where(CoffeePurchaseFinanceLink.purchase_source_id != exclude_source_id)
    used_sq = used_sq.correlate(Invoice).scalar_subquery()
    invoices: dict[int, Invoice] = {}
    caps: dict[int, Decimal] = {}
    used: dict[int, Decimal] = {}
    for inv, assigned, red_total, red_coffee, used_total in db.execute(
        select(Invoice, assigned_sq, red_total_sq, red_coffee_sq, used_sq).where(Invoice.id.in_(ids))
    ).all():
        invoices[int(inv.id)] = inv
        caps[int(inv.id)] = _coffee_cap_value(inv, assigned, red_total, red_coffee)
        used[int(inv.id)] = Decimal(used_total or 0)
    return invoices, caps, used


def coffee_invoice_cap(db, invoice):
    """Allocated gross value, net of coffee red allocations and whole-invoice offsets."""
    return coffee_invoice_caps_batch(db, [invoice]).get(invoice.id, Decimal("0"))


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
