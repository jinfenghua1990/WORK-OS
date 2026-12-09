"""Read-only exhibition project accounting and contract reconciliation.

No business invoice, bank fact, or journal is created or changed here.
"""
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.foundation.models import Entity
from app.modules.ledger.models import Account, JournalEntry, JournalLine
from app.modules.treasury.models import Invoice
from app.modules.business_bridge.models import alloc, classify
from . import finance_links as fin
from .models import ExhibitionContract, ExhibitionExpense, ExhibitionInvoiceLink, ExhibitionPayment, ExhibitionProject, ExhibitionTargetLink

ZERO = Decimal("0")
ACTIVE_CONTRACTS = {"signed", "performing", "completed"}


def account_summary(rows):
    """Preserve debit/credit signs, including reversal postings and negative profit."""
    revenue = sum((credit - debit for _, _, cat, debit, credit, _ in rows if cat == "revenue"), ZERO)
    expense = sum((debit - credit for _, _, cat, debit, credit, _ in rows if cat == "expense"), ZERO)
    return {
        "revenue": str(revenue) if rows else None,
        "expense": str(expense) if rows else None,
        "profit": str(revenue - expense) if rows else None,
        "line_count": sum(count for *_, count in rows),
        "accounts": [
            {"code": code, "name": name, "category": cat, "debit": str(debit), "credit": str(credit),
             "net": str(credit - debit if cat == "revenue" else debit - credit), "line_count": count}
            for code, name, cat, debit, credit, count in rows
        ],
    }


def accounting(db: Session, project: ExhibitionProject, period: str | None):
    # Original reversed entries still belong to their original periods. The
    # posted reversing entry offsets them in its own period, exactly as GL does.
    query = (select(Account.code, Account.name, Account.category,
                    func.sum(JournalLine.base_debit), func.sum(JournalLine.base_credit), func.count(JournalLine.id))
             .select_from(JournalLine)
             .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
             .join(Account, Account.id == JournalLine.account_id)
             .where(JournalEntry.entity_id == project.entity_id,
                    JournalLine.business_line_id == project.business_line_id,
                    JournalLine.project_id == project.id,
                    JournalEntry.status.in_(("posted", "reversed")),
                    JournalEntry.entry_type != "opening",
                    Account.category.in_(("revenue", "expense")))
             .group_by(Account.code, Account.name, Account.category)
             .order_by(Account.code))
    if period:
        query = query.where(JournalEntry.period_ym == period)
    result = account_summary(db.execute(query).all())
    result.update(period=period, currency=db.get(Entity, project.entity_id).base_currency)
    return result


def contract_row(contract, verified, invoiced, parent_contract_no=None):
    active = contract.status in ACTIVE_CONTRACTS
    role_labels = {"income_main": "上游收入主合同", "income_amendment": "收入补充协议", "expense": "支出合同"}
    return {"id": contract.id, "contract_no": contract.contract_no, "name": contract.name,
            "direction": contract.direction, "contract_role": contract.contract_role,
            "contract_role_label": role_labels.get(contract.contract_role, contract.contract_role),
            "parent_contract_no": parent_contract_no, "status": contract.status,
            "gross_amount": str(contract.gross_amount), "verified_payment": str(verified),
            "invoice_gross": str(invoiced),
            "contract_payment_gap": str(contract.gross_amount - verified) if active else None,
            "contract_invoice_gap": str(contract.gross_amount - invoiced) if active else None}


def reconciliations(db: Session, project: ExhibitionProject):
    contracts = {c.id: c for c in db.execute(select(ExhibitionContract)
                 .where(ExhibitionContract.project_id == project.id).order_by(ExhibitionContract.id)).scalars()}
    paid = dict.fromkeys(contracts, ZERO)
    billed = dict.fromkeys(contracts, ZERO)
    other_payments = {"in": ZERO, "out": ZERO}
    issue_counts = {"unverified_payment": 0, "unmatched_payment": 0, "unmatched_invoice": 0,
                    "void_claim": 0}
    payments = db.execute(select(ExhibitionPayment).where(ExhibitionPayment.project_id == project.id)).scalars().all()
    for payment in payments:
        data = fin.enrich(db, "payment", payment, project, {})
        verified = Decimal(data["verified_amount"])
        if data["finance_state"] != "verified":
            issue_counts["unverified_payment"] += 1
            continue
        contract = contracts.get(payment.contract_id)
        if not contract or payment.direction != ("in" if contract.direction == "income" else "out"):
            issue_counts["unmatched_payment"] += 1
            other_payments[payment.direction] += verified
        else:
            paid[contract.id] += verified

    invoices = db.execute(
        select(Invoice.direction, Invoice.currency_code, Invoice.tax_status,
               classify.c.net, classify.c.tax, ExhibitionInvoiceLink.contract_id, ExhibitionInvoiceLink.expense_id)
        .select_from(classify).join(alloc, alloc.c.id == classify.c.allocation_id)
        .join(Invoice, Invoice.id == alloc.c.invoice_id)
        .join(ExhibitionTargetLink, ExhibitionTargetLink.target_id == classify.c.target_id)
        .outerjoin(ExhibitionInvoiceLink, (ExhibitionInvoiceLink.claim_id == classify.c.id) &
                   (ExhibitionInvoiceLink.project_id == project.id))
        .where(ExhibitionTargetLink.project_id == project.id, classify.c.active.is_(True),
               alloc.c.active.is_(True), alloc.c.business_line_id == project.business_line_id,
               Invoice.entity_id == project.entity_id)).all()
    totals = {}
    expense_invoice_totals = {}
    for direction, currency, tax_status, net, tax, contract_id, expense_id in invoices:
        if tax_status == "void":
            issue_counts["void_claim"] += 1
            continue
        key = (direction, currency)
        row = totals.setdefault(key, {"count": 0, "net": ZERO, "tax": ZERO, "gross": ZERO})
        row["count"] += 1
        row["net"] += net
        row["tax"] += tax
        row["gross"] += net + tax
        contract = contracts.get(contract_id)
        if contract_id is not None:
            if (not contract or currency != project.budget_currency or
                    direction != ("output" if contract.direction == "income" else "input")):
                issue_counts["unmatched_invoice"] += 1
                continue
            billed[contract.id] += net + tax
        elif expense_id is not None:
            expense = db.get(ExhibitionExpense, expense_id)
            if not expense or expense.project_id != project.id or currency != project.budget_currency or direction != "input":
                issue_counts["unmatched_invoice"] += 1
                continue
            row = expense_invoice_totals.setdefault(expense.id, {
                "expense_id": expense.id, "description": expense.description, "currency": currency,
                "count": 0, "net": ZERO, "tax": ZERO, "gross": ZERO,
            })
            row["count"] += 1
            row["net"] += net
            row["tax"] += tax
            row["gross"] += net + tax
        else:
            issue_counts["unmatched_invoice"] += 1

    return {
        "currency": project.budget_currency,
        "contracts": [contract_row(c, paid[c.id], billed[c.id],
            contracts[c.parent_contract_id].contract_no if c.parent_contract_id in contracts else None)
            for c in contracts.values()],
        "invoices": [{"direction": k[0], "currency": k[1],
                      **{key: str(value) if isinstance(value, Decimal) else value for key, value in v.items()}}
                     for k, v in sorted(totals.items())],
        "expense_invoices": [{key: str(value) if isinstance(value, Decimal) else value for key, value in row.items()}
                             for row in expense_invoice_totals.values()],
        "unmatched_verified_payments": {k: str(v) for k, v in other_payments.items()},
        "issues": issue_counts,
    }


def report(db: Session, project: ExhibitionProject, period: str | None):
    return {"accounting": accounting(db, project, period), "reconciliation": reconciliations(db, project)}
