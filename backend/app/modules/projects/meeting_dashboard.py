"""Read-only project dashboard. Amounts are separate business and accounting views."""
from decimal import Decimal

ZERO = Decimal("0")
ACTIVE_CONTRACTS = {"signed", "performing", "completed"}


def contract_progress(row):
    """Keep signed difference, positive remainder and excess separate."""
    active = row["status"] in ACTIVE_CONTRACTS
    total = Decimal(row["gross_amount"])
    result = {}
    for key, source in (("payment", "verified_payment"), ("invoice", "invoice_gross")):
        actual = Decimal(row[source])
        gap = total - actual
        result[key + "_remaining"] = str(max(gap, ZERO)) if active else None
        result[key + "_excess"] = str(max(-gap, ZERO)) if active else None
        result[key + "_progress"] = str((actual / total * 100).quantize(Decimal("0.01"))) if active and total > ZERO else None
        result[key + "_state"] = (
            "inactive" if not active else "review" if actual < ZERO else "excess" if gap < ZERO
            else "complete" if gap == ZERO else "partial" if actual > ZERO else "pending"
        )
    return result


def summarize(reconciliation, expenses, budget, fundings, accounting):
    """Do not add expense-reference payments to the already verified bank total.

    Direct expense payments and reused project payments are counted in reconciliation
    exactly once. Only a verified one-to-one employee reimbursement can be attributed
    as a separate whole bank payment. Batch reimbursements stay in a separate view.
    """
    totals = reconciliation["contract_totals"]
    contracts = reconciliation["contracts"]
    cash = {d: Decimal(reconciliation["unmatched_verified_payments"][d]) for d in ("in", "out")}
    for c in contracts:
        cash["in" if c["direction"] == "income" else "out"] += Decimal(c["verified_payment"])
    employee_bank = {}
    for r in expenses:
        if r["payer_type"] == "employee" and r["reimbursement_status"] != "self_paid":
            for link in r["finance_links"]:
                if link.get("state") == "reimbursed" and link.get("bank_tx_id") and not link.get("bank_batch"):
                    employee_bank[link["bank_tx_id"]] = Decimal(link["amount"])
    employee_paid = sum(employee_bank.values(), ZERO)
    cash["out"] += employee_paid
    expense_totals = {key: sum((Decimal(r[key]) for r in expenses), ZERO) for key in
                      ("amount", "paid_amount", "unpaid_amount", "self_paid_amount", "missing_invoice_amount")}
    funding_totals = {key: sum((Decimal(r[key]) for r in fundings), ZERO) for key in
                      ("committed_amount", "verified_amount", "verified_outstanding",
                       "principal_return_verified", "profit_distribution_verified", "remaining_principal")}
    alerts = []

    def alert(kind, record_type, record_id, reference, amount, **extra):
        alerts.append({"kind": kind, "record_type": record_type, "record_id": record_id,
                       "reference": reference, "amount": str(amount) if amount is not None else None,
                       "currency": reconciliation["currency"], **extra})

    for r in expenses:
        args = ("expense", r["id"], r["description"])
        if r["invoice_state"] == "missing":
            alert("expense_missing_invoice", *args, r["amount"], date=r["incurred_on"])
        elif r["invoice_state"] == "review":
            alert("expense_invoice_review", *args, r["amount"], date=r["incurred_on"])
        if r["payment_state"] in {"review", "batch_review"}:
            alert("expense_payment_review", *args, r["amount"], date=r["incurred_on"])
        elif Decimal(r["unpaid_amount"]) > ZERO:
            alert("expense_unpaid", *args, r["unpaid_amount"], date=r["incurred_on"])

    for c in contracts:
        if c["status"] not in ACTIVE_CONTRACTS:
            continue
        args = ("contract", c["id"], c["contract_no"] + " · " + c["name"])
        for key in ("payment", "invoice"):
            remaining = Decimal(c[key + "_remaining"])
            excess = Decimal(c[key + "_excess"])
            if remaining > ZERO:
                alert("contract_" + key + "_remaining", *args, remaining, direction=c["direction"])
            if excess > ZERO:
                alert("contract_" + key + "_excess", *args, excess, direction=c["direction"])

    # No-contract expense is allowed; it is not a contract assignment error.
    for item in reconciliation["issue_details"]:
        if item["record_type"] == "expense" and item["kind"] in {"unverified_payment", "unmatched_payment"}:
            continue  # Already covered by independent expense state.
        alerts.append(item.copy())
    for r in fundings:
        if Decimal(r["verified_outstanding"]) > ZERO:
            alert("funding_outstanding", "funding", r["id"], r["investor_name"], r["verified_outstanding"])
        if r.get("finance_state") == "needs_review" or r.get("payout_pending_count") or not r.get("investor_party_id"):
            alert("funding_review", "funding", r["id"], r["investor_name"], None)

    counts = {}
    for item in alerts:
        counts[item["kind"]] = counts.get(item["kind"], 0) + 1
    income = Decimal(totals["income"]["contract_amount"])
    # An explicit budget is a plan, not an estimate synthesized from incomplete records.
    forecast = income - budget if budget is not None and totals["income"]["count"] else None
    return {
        "currency": reconciliation["currency"], "accounting": accounting,
        "contract_income": str(income), "contract_expense": totals["expense"]["contract_amount"],
        "budget_total": str(budget) if budget is not None else None,
        "budget_surplus": str(forecast) if forecast is not None else None,
        "cash_in": str(cash["in"]), "cash_out": str(cash["out"]),
        "cash_net": str(cash["in"] - cash["out"]), "employee_bank_reimbursed": str(employee_paid),
        "contract_totals": totals,
        "expenses": {k: str(v) for k, v in expense_totals.items()},
        "funding": {k: str(v) for k, v in funding_totals.items()},
        "issue_counts": counts, "issue_details": alerts,
    }


def dashboard(db, project):
    from sqlalchemy import select
    from .models import ExhibitionBudgetLine
    from .router import expense_rows, funding_rows
    from .operating_report import accounting, reconciliations

    reconciliation = reconciliations(db, project)
    budgets = db.execute(select(ExhibitionBudgetLine).where(
        ExhibitionBudgetLine.project_id == project.id)).scalars().all()
    budget = sum((b.initial_amount + b.approved_adjustment for b in budgets), ZERO) if budgets else None
    return summarize(reconciliation, expense_rows(db, project.id), budget,
                     funding_rows(db, project.id), accounting(db, project, None))
