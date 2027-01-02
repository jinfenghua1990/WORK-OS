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
from .conference_verification import verify
from app.modules.foundation.models import Party
from .meeting_dashboard import contract_progress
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
    entity = db.get(Entity, project.entity_id)
    result.update(period=period, currency=entity.base_currency if entity else "CNY")
    return result


def contract_row(contract, verified, invoiced, parent_contract_no=None):
    active = contract.status in ACTIVE_CONTRACTS
    role_labels = {"income_main": "上游收入主合同", "income_amendment": "收入补充协议", "expense": "支出合同"}
    row = {"id": contract.id, "contract_no": contract.contract_no, "name": contract.name,
            "direction": contract.direction, "contract_role": contract.contract_role,
            "contract_role_label": role_labels.get(contract.contract_role, contract.contract_role),
            "parent_contract_no": parent_contract_no, "status": contract.status,
            "gross_amount": str(contract.gross_amount), "verified_payment": str(verified),
            "invoice_gross": str(invoiced),
            "contract_payment_gap": str(contract.gross_amount - verified) if active else None,
            "contract_invoice_gap": str(contract.gross_amount - invoiced) if active else None}
    row.update(contract_progress(row))
    return row


def contract_totals(rows):
    """Sum per-contract gaps without netting overpayments against other contracts."""
    result = {}
    for direction in ("income", "expense"):
        totals = dict.fromkeys(("contract_amount", "invoice_amount", "verified_payment",
                               "payment_remaining", "payment_excess", "invoice_remaining", "invoice_excess"), ZERO)
        count = 0
        for row in rows:
            if row["direction"] != direction or row["status"] not in ACTIVE_CONTRACTS:
                continue
            count += 1
            totals["contract_amount"] += Decimal(row["gross_amount"])
            totals["invoice_amount"] += Decimal(row["invoice_gross"])
            totals["verified_payment"] += Decimal(row["verified_payment"])
            for kind in ("payment", "invoice"):
                gap = Decimal(row[f"contract_{kind}_gap"])
                totals[f"{kind}_remaining"] += max(gap, ZERO)
                totals[f"{kind}_excess"] += max(-gap, ZERO)
        result[direction] = {"count": count, **{key: str(value) for key, value in totals.items()}}
    return result


def reconciliations(db: Session, project: ExhibitionProject):
    contracts = {c.id: c for c in db.execute(select(ExhibitionContract)
                 .where(ExhibitionContract.project_id == project.id).order_by(ExhibitionContract.id)).scalars()}
    paid = dict.fromkeys(contracts, ZERO)
    billed = dict.fromkeys(contracts, ZERO)
    bank_facts = {i: [] for i in contracts}
    invoice_facts = {i: [] for i in contracts}
    other_payments = {"in": ZERO, "out": ZERO}
    issue_counts = {"unverified_payment": 0, "unmatched_payment": 0, "unmatched_invoice": 0,
                    "void_claim": 0, "inactive_contract": 0}
    issue_details = []

    def issue(kind, **detail):
        issue_counts[kind] += 1
        issue_details.append({"kind": kind, **detail})

    payment_matter = {}
    for expense in db.execute(select(ExhibitionExpense).where(ExhibitionExpense.project_id == project.id)).scalars():
        for payment_id in fin.expense_payment_ids(db, expense):
            payment_matter[payment_id] = expense.id

    payments = db.execute(select(ExhibitionPayment).where(ExhibitionPayment.project_id == project.id)).scalars().all()
    for payment in payments:
        data = fin.enrich(db, "payment", payment, project, {})
        verified = Decimal(data["verified_amount"])
        detail = {"record_type": "payment", "record_id": payment.id,
                  "reference": payment.counterparty or f"收付款 #{payment.id}",
                  "date": payment.paid_on.isoformat(), "direction": payment.direction,
                  "amount": str(payment.amount), "currency": project.budget_currency,
                  "contract_id": payment.contract_id, "finance_state": data["finance_state"]}
        if payment.contract_id in contracts:
            expected_direction = "in" if contracts[payment.contract_id].direction == "income" else "out"
            bank_facts[payment.contract_id].extend({**link, "matter": payment_matter.get(payment.id),
                "state": link["state"] if payment.direction == expected_direction else "invalid"} for link in data["finance_links"])
        if data["finance_state"] != "verified":
            issue("unverified_payment", **detail)
            continue
        contract = contracts.get(payment.contract_id)
        if not contract or payment.direction != ("in" if contract.direction == "income" else "out"):
            issue("unmatched_payment", **detail)
            other_payments[payment.direction] += verified
        else:
            paid[contract.id] += verified
            if contract.status not in ACTIVE_CONTRACTS:
                issue("inactive_contract", **detail)

    direct_expenses=db.execute(select(ExhibitionExpense,fin.Link).join(fin.Link,fin.Link.expense_id==ExhibitionExpense.id)
        .where(ExhibitionExpense.project_id==project.id,fin.Link.released_at.is_(None),
            fin.Link.bank_tx_id.is_not(None))).all()
    for expense,link in direct_expenses:
        view=fin.link_view(db,link,"expense",expense,project)
        detail={"record_type":"expense","record_id":expense.id,"finance_link_id":link.id,"reference":expense.description,
                "date":view.get("date",expense.incurred_on.isoformat()),"direction":"out","amount":view["amount"],
                "currency":project.budget_currency,"contract_id":expense.contract_id,"finance_state":view["state"]}
        if expense.contract_id in contracts:
            bank_facts[expense.contract_id].append({**view, "matter": expense.id,
                "state": view["state"] if contracts[expense.contract_id].direction == "expense" else "invalid"})
        if view["state"]!="verified":
            issue("unverified_payment",**detail)
        elif expense.contract_id in contracts and contracts[expense.contract_id].direction=="expense":
            paid[expense.contract_id]+=Decimal(view["amount"])
            if contracts[expense.contract_id].status not in ACTIVE_CONTRACTS:
                issue("inactive_contract", **detail)
        else:
            other_payments["out"]+=Decimal(view["amount"])
            issue("unmatched_payment",**detail)

    invoices = db.execute(
        select(classify.c.id, Invoice.id, Invoice.counterparty_name, Invoice.invoice_no, Invoice.issue_date, Invoice.direction, Invoice.currency_code, Invoice.tax_status,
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
    for claim_id, invoice_id, counterparty, invoice_no, issue_date, direction, currency, tax_status, net, tax, contract_id, expense_id in invoices:
        detail = {"record_type": "invoice_claim", "record_id": claim_id,
                  "reference": invoice_no, "date": issue_date.isoformat(), "direction": direction,
                  "amount": str(net + tax), "currency": currency,
                  "contract_id": contract_id, "finance_state": tax_status}
        fact = {"invoice_id": invoice_id, "counterparty": counterparty, "amount": str(net + tax), "currency": currency, "matter": expense_id}
        if tax_status == "void":
            linked_contract = contract_id
            if linked_contract is None and expense_id is not None:
                expense = db.get(ExhibitionExpense, expense_id)
                linked_contract = expense.contract_id if expense and expense.project_id == project.id else None
            if linked_contract in contracts:
                invoice_facts[linked_contract].append({**fact, "invalid": True})
            issue("void_claim", **detail)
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
                if contract:
                    invoice_facts[contract.id].append({**fact, "invalid": True})
                issue("unmatched_invoice", **detail)
                continue
            invoice_facts[contract.id].append(fact)
            billed[contract.id] += net + tax
            if contract.status not in ACTIVE_CONTRACTS:
                issue("inactive_contract", **detail)
        elif expense_id is not None:
            expense = db.get(ExhibitionExpense, expense_id)
            if not expense or expense.project_id != project.id or currency != project.budget_currency or direction != "input":
                issue("unmatched_invoice", **detail)
                continue
            row = expense_invoice_totals.setdefault(expense.id, {
                "expense_id": expense.id, "description": expense.description, "currency": currency,
                "count": 0, "net": ZERO, "tax": ZERO, "gross": ZERO,
            })
            row["count"] += 1
            row["net"] += net
            row["tax"] += tax
            row["gross"] += net + tax
            if expense.contract_id is not None:
                contract=contracts.get(expense.contract_id)
                if contract and contract.direction=="expense":
                    invoice_facts[contract.id].append(fact)
                    billed[contract.id]+=net+tax
                    if contract.status not in ACTIVE_CONTRACTS:
                        issue("inactive_contract", **{**detail, "contract_id": contract.id})
                else:
                    issue("unmatched_invoice",**detail)
        else:
            issue("unmatched_invoice", **detail)

    contract_rows = [contract_row(c, paid[c.id], billed[c.id],
        contracts[c.parent_contract_id].contract_no if c.parent_contract_id in contracts else None)
        for c in contracts.values()]
    for row in contract_rows:
        contract = contracts[row["id"]]
        party = db.get(Party, contract.party_id) if contract.party_id else None
        row["verification"] = verify(invoice_facts[contract.id], bank_facts[contract.id], project.budget_currency,
            party.name if party else "", contract.gross_amount, inactive=contract.status not in ACTIVE_CONTRACTS)
    return {
        "currency": project.budget_currency,
        "contracts": contract_rows,
        "contract_totals": contract_totals(contract_rows),
        "issue_details": sorted(issue_details, key=lambda item: (item["date"], item["record_type"], item["record_id"]), reverse=True),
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

