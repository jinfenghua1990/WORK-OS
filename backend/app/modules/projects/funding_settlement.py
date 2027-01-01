"""Cooperation cash settlement: business plans and immutable source references, never GL posting."""
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select

from app.modules.foundation.models import Party
from .models import ExhibitionFunding, ExhibitionFundingPayout as Payout, ExhibitionProject, ExhibitionContract, ExhibitionPayment, ExhibitionExpense
from . import finance_links as fin, operating_report

ZERO=Decimal("0")


class PayoutIn(BaseModel):
    kind: Literal["principal_return","profit_distribution"]
    amount: Decimal = Field(gt=0,max_digits=20,decimal_places=4)
    planned_on: date
    reason: str = Field(min_length=1,max_length=500)


class BindPartyIn(BaseModel):
    party_id: int = Field(gt=0)


class ReasonIn(BaseModel):
    reason: str = Field(min_length=1,max_length=500)


class CloseIn(ReasonIn):
    accept_remaining: bool = False


def party(db, project, party_id):
    p=db.get(Party,party_id)
    if not p or not p.is_active or p.entity_id not in (None,project.entity_id):
        fin.fail("FUNDING_PARTY_INVALID","请选择本经营主体有效的合作往来单位",422)
    return p


def rows(db, project_id, funding_id=None, active=False):
    q=select(Payout).where(Payout.project_id==project_id)
    if funding_id is not None: q=q.where(Payout.funding_id==funding_id)
    if active: q=q.where(Payout.cancelled_at.is_(None))
    return db.execute(q.order_by(Payout.id)).scalars().all()


def total(records,kind):
    return sum((r.amount for r in records if r.kind==kind and not r.cancelled_at),ZERO)


def profit_limit(db,project):
    a=operating_report.accounting(db,project,None)
    # Numeric comparison only in the same currency; no implicit FX or distributable-profit assumption.
    limit=None if a["profit"] is None or a["currency"]!=project.budget_currency else max(Decimal(a["profit"]),ZERO)
    return a,limit


def validate_payout(db,project,payout,new=False):
    if payout.cancelled_at: fin.fail("PAYOUT_CANCELLED","已取消的付款计划不能核对")
    f=db.get(ExhibitionFunding,payout.funding_id)
    if not f or f.project_id!=project.id or not f.investor_party_id:
        fin.fail("FUNDING_PARTY_REQUIRED","合作人须先关联真实往来单位")
    party(db,project,f.investor_party_id)
    received=fin.enrich(db,"funding",f,project,{})
    # Refuse to use a partially invalid funding balance to allocate a payout.
    if any(l["state"]!="verified" for l in received["finance_links"]):
        fin.fail("FUNDING_NEEDS_REVIEW","合作投入存在失效流水，请先复核")
    if Decimal(received["verified_amount"])<=ZERO:
        fin.fail("FUNDING_NOT_RECEIVED","没有已核对合作投入，不能登记退回或分配")
    if payout.kind=="principal_return":
        planned=total(rows(db,project.id,f.id,True),"principal_return")+(payout.amount if new else ZERO)
        if planned>Decimal(received["verified_amount"]):
            fin.fail("PRINCIPAL_RETURN_OVERFLOW","计划退回本金合计超过真实已核对投入")
    else:
        _,limit=profit_limit(db,project)
        planned=total(rows(db,project.id,active=True),"profit_distribution")+(payout.amount if new else ZERO)
        if limit is None or planned>limit:
            fin.fail("PROFIT_DISTRIBUTION_LIMIT","无同币种已过账正利润或计划分配超过项目账面利润；不得将认缴、合同金额或手工收入视为可分配利润")


def guard_receipt_release(db,funding,project,link):
    planned=rows(db,project.id,funding.id,True)
    if not planned:return
    remaining=sum((Decimal(v["amount"]) for v in fin.enrich(db,"funding",funding,project,{})["finance_links"]
        if v["id"]!=link.id and v["state"]=="verified"),ZERO)
    if remaining<total(planned,"principal_return") or remaining<=ZERO:
        fin.fail("FUNDING_PAYOUT_EXISTS","解除到账关联将影响合作资金退回或分配计划，请先更正相关计划")


def decorate(db, funding, project, data):
    from .router import as_dict
    plans=rows(db,project.id,funding.id)
    out=[]
    for p in plans:
        v=fin.enrich(db,"payout",p,project,as_dict(p))
        if p.cancelled_at:v["finance_state"]="cancelled"
        out.append(v)
    planned={kind:total(plans,kind) for kind in ("principal_return","profit_distribution")}
    verified={kind:sum((Decimal(v["verified_amount"]) for v in out if v["kind"]==kind and not v["cancelled_at"]),ZERO) for kind in planned}
    data.update(payouts=out,principal_return_planned=str(planned["principal_return"]),
        principal_return_verified=str(verified["principal_return"]),profit_distribution_planned=str(planned["profit_distribution"]),
        profit_distribution_verified=str(verified["profit_distribution"]),
        remaining_principal=str(Decimal(data["verified_amount"])-verified["principal_return"]),
        payout_pending_count=sum(v["finance_state"] not in {"verified","cancelled"} for v in out))
    return data


def summary(db,project, fundings=None):
    from .router import funding_rows
    records=funding_rows(db,project.id) if fundings is None else fundings
    a,limit=profit_limit(db,project)
    keys=("committed_amount","verified_amount","verified_outstanding","principal_return_planned","principal_return_verified",
          "profit_distribution_planned","profit_distribution_verified","remaining_principal")
    sums={key:sum((Decimal(r[key]) for r in records),ZERO) for key in keys}
    issues=[]
    for r in records:
        p=db.get(Party,r["investor_party_id"]) if r["investor_party_id"] else None
        if not p or not p.is_active or p.entity_id not in (None,project.entity_id):issues.append(f'{r["investor_name"]}：未确认合作往来单位')
        if any(l["state"]!="verified" for l in r["finance_links"]):issues.append(f'{r["investor_name"]}：到账来源需复核')
        if Decimal(r["remaining_principal"])<ZERO or Decimal(r["principal_return_planned"])>Decimal(r["verified_amount"]):
            issues.append(f'{r["investor_name"]}：退回计划超出有效投入')
        if r["payout_pending_count"]:issues.append(f'{r["investor_name"]}：有未核对或失效付款计划')
    if sums["profit_distribution_planned"]>ZERO and (limit is None or sums["profit_distribution_planned"]>limit):
        issues.append("利润分配超过当前同币种账面利润，需财务复核")
    return {"currency":project.budget_currency,"project_status":project.status,"funding_count":len(records),
        "accounting_currency":a["currency"],"accounting_profit":a["profit"],"profit_limit":str(limit) if limit is not None else None,
        "unallocated_profit_limit":str(max(limit-sums["profit_distribution_planned"],ZERO)) if limit is not None else None,
        **{k:str(v) for k,v in sums.items()},
        "verified_cooperation_net_cash":str(sums["verified_amount"]-sums["principal_return_verified"]-sums["profit_distribution_verified"]),
        "issues":issues,"fundings":records}


CATEGORY_LABELS = {
    "funding_inflow": "出资到账（银行核对）",
    "manual_receipt": "历史手工到账（非核对）",
    "principal_return": "投入本金退回",
    "profit_distribution": "利润分配支出",
}

STATE_LABELS = {
    "verified": "银行已核对",
    "unmatched": "待核对付款",
    "invalid": "来源需复核",
    "cancelled": "已取消",
    "manual_unverified": "手工登记（非核对）",
}


def cashflow(db, project: ExhibitionProject, funding_id: int | None = None) -> dict:
    """Read-only chronological investor funding inflow/outflow ledger for one project.

    Never creates or modifies accounting entries or bank transactions. Only verified
    bank links affect running principal and net cash balances; manual receipts,
    pending payout plans, cancelled plans, and invalid links are explicitly separated.
    """
    from .router import funding_rows

    all_records = funding_rows(db, project.id)
    if funding_id is not None and not any(r["id"] == funding_id for r in all_records):
        fin.fail("FUNDING_NOT_FOUND", "投入资金记录不存在", 404)

    base_summary = summary(db, project, fundings=all_records)
    investors: list[dict] = []
    raw_entries: list[dict] = []

    for r in all_records:
        fid = r["id"]
        inv_name = r["investor_name"]
        party_id = r.get("investor_party_id")
        party_name = r.get("investor_party_name")
        committed = Decimal(r["committed_amount"])
        verified_in = Decimal(r["verified_amount"])
        manual_in = Decimal(r.get("received_amount") or "0")
        pr_planned = Decimal(r["principal_return_planned"])
        pr_verified = Decimal(r["principal_return_verified"])
        pd_planned = Decimal(r["profit_distribution_planned"])
        pd_verified = Decimal(r["profit_distribution_verified"])
        verified_out = pr_verified + pd_verified
        net_cash = verified_in - verified_out

        inflow_links = r.get("finance_links") or []
        payouts = r.get("payouts") or []
        manual_receipts = r.get("receipts") or []

        investors.append({
            "funding_id": fid,
            "investor_name": inv_name,
            "investor_party_id": party_id,
            "investor_party_name": party_name,
            "share_note": r.get("share_note") or "",
            "note": r.get("note") or "",
            "committed_amount": str(committed),
            "arrival_status": r.get("arrival_status") or ("verified" if verified_in >= committed and committed > ZERO else "unmatched"),
            "finance_state": r.get("finance_state") or "unmatched",
            "verified_inflow": str(verified_in),
            "verified_outstanding": str(r["verified_outstanding"]),
            "manual_receipt_amount": str(manual_in),
            "principal_return_planned": str(pr_planned),
            "principal_return_verified": str(pr_verified),
            "remaining_principal": str(r["remaining_principal"]),
            "profit_distribution_planned": str(pd_planned),
            "profit_distribution_verified": str(pd_verified),
            "verified_outflow": str(verified_out),
            "verified_net_cash": str(net_cash),
            "payout_pending_count": r["payout_pending_count"],
            "inflow_count": len(inflow_links),
            "manual_receipt_count": len(manual_receipts),
            "outflow_count": sum(1 for p in payouts if not p.get("cancelled_at")),
            "editable": len(inflow_links) == 0 and len(payouts) == 0,
        })

        for link in inflow_links:
            amt = Decimal(link.get("amount") or "0")
            state = link.get("state") or "invalid"
            is_verified = state == "verified"
            tx_date = link.get("date") or ""
            raw_entries.append({
                "entry_key": f"inflow-link-{link['id']}",
                "_sort": (tx_date or "9999-12-31", 0, int(link["id"])),
                "funding_id": fid,
                "investor_name": inv_name,
                "investor_party_id": party_id,
                "investor_party_name": party_name,
                "payout_id": None,
                "finance_link_id": link["id"],
                "direction": "in",
                "category": "funding_inflow",
                "category_label": CATEGORY_LABELS["funding_inflow"],
                "occurred_on": tx_date or None,
                "planned_on": None,
                "tx_date": tx_date or None,
                "currency": link.get("currency") or project.budget_currency,
                "inflow_amount": str(amt),
                "outflow_amount": "0.0000",
                "_verified_in": amt if is_verified else ZERO,
                "_verified_pr_out": ZERO,
                "_verified_pd_out": ZERO,
                "state": state if state in STATE_LABELS else "invalid",
                "state_label": STATE_LABELS.get(state, STATE_LABELS["invalid"]),
                "counts_in_balance": is_verified,
                "bank_tx_id": link.get("bank_tx_id"),
                "bank_reference": link.get("reference"),
                "bank_account_name": link.get("bank_account_name"),
                "counterparty": link.get("counterparty"),
                "accounts": link.get("accounts") or [],
                "journal_entry_id": link.get("journal_entry_id"),
                "journal_entry_no": link.get("journal_entry_no"),
                "journal_period_ym": link.get("journal_period_ym"),
                "preview_kind": "funding" if link.get("bank_tx_id") else None,
                "preview_target_id": fid if link.get("bank_tx_id") else None,
                "note": link.get("reason") or "",
            })

        for rec in manual_receipts:
            amt = Decimal(str(rec.get("amount") or "0"))
            rec_date = str(rec.get("received_on") or "")[:10]
            raw_entries.append({
                "entry_key": f"manual-receipt-{rec['id']}",
                "_sort": (rec_date or "9999-12-31", 1, int(rec["id"])),
                "funding_id": fid,
                "investor_name": inv_name,
                "investor_party_id": party_id,
                "investor_party_name": party_name,
                "payout_id": None,
                "finance_link_id": None,
                "direction": "in",
                "category": "manual_receipt",
                "category_label": CATEGORY_LABELS["manual_receipt"],
                "occurred_on": rec_date or None,
                "planned_on": None,
                "tx_date": None,
                "currency": project.budget_currency,
                "inflow_amount": str(amt),
                "outflow_amount": "0.0000",
                "_verified_in": ZERO,
                "_verified_pr_out": ZERO,
                "_verified_pd_out": ZERO,
                "state": "manual_unverified",
                "state_label": STATE_LABELS["manual_unverified"],
                "counts_in_balance": False,
                "bank_tx_id": None,
                "bank_reference": None,
                "bank_account_name": rec.get("account_name") or None,
                "counterparty": inv_name,
                "accounts": [],
                "journal_entry_id": None,
                "journal_entry_no": None,
                "journal_period_ym": None,
                "preview_kind": None,
                "preview_target_id": None,
                "note": rec.get("note") or "历史手工到账登记，不计入财务已核对资金",
            })

        for p in payouts:
            pid_out = int(p["id"])
            kind = str(p["kind"])
            planned_amt = Decimal(str(p["amount"]))
            planned_date = str(p.get("planned_on") or "")[:10]
            p_links = p.get("finance_links") or []
            primary_link = p_links[0] if p_links else None
            state = "cancelled" if p.get("cancelled_at") else str(p.get("finance_state") or "unmatched")
            if state not in STATE_LABELS:
                state = "invalid"
            is_verified = state == "verified"
            tx_date = (primary_link.get("date") if primary_link else None) or None
            effective_date = tx_date or planned_date
            verified_amt = Decimal(str(p.get("verified_amount") or "0")) if is_verified else ZERO
            display_out = verified_amt if is_verified else planned_amt
            note_text = p.get("reason") or ""
            if p.get("cancel_reason"):
                note_text = f"{note_text}（取消原因：{p['cancel_reason']}）" if note_text else f"取消原因：{p['cancel_reason']}"
            raw_entries.append({
                "entry_key": f"payout-{pid_out}",
                "_sort": (effective_date or "9999-12-31", 2, pid_out),
                "funding_id": fid,
                "investor_name": inv_name,
                "investor_party_id": party_id,
                "investor_party_name": party_name,
                "payout_id": pid_out,
                "finance_link_id": primary_link["id"] if primary_link else None,
                "direction": "out",
                "category": kind,
                "category_label": CATEGORY_LABELS.get(kind, kind),
                "occurred_on": effective_date or None,
                "planned_on": planned_date or None,
                "tx_date": tx_date,
                "currency": (primary_link.get("currency") if primary_link else None) or project.budget_currency,
                "inflow_amount": "0.0000",
                "outflow_amount": str(display_out),
                "planned_amount": str(planned_amt),
                "_verified_in": ZERO,
                "_verified_pr_out": verified_amt if (is_verified and kind == "principal_return") else ZERO,
                "_verified_pd_out": verified_amt if (is_verified and kind == "profit_distribution") else ZERO,
                "state": state,
                "state_label": STATE_LABELS[state],
                "counts_in_balance": is_verified,
                "bank_tx_id": primary_link.get("bank_tx_id") if primary_link else None,
                "bank_reference": primary_link.get("reference") if primary_link else None,
                "bank_account_name": primary_link.get("bank_account_name") if primary_link else None,
                "counterparty": primary_link.get("counterparty") if primary_link else party_name,
                "accounts": (primary_link.get("accounts") if primary_link else None) or [],
                "journal_entry_id": primary_link.get("journal_entry_id") if primary_link else None,
                "journal_entry_no": primary_link.get("journal_entry_no") if primary_link else None,
                "journal_period_ym": primary_link.get("journal_period_ym") if primary_link else None,
                "preview_kind": "payout" if (primary_link and primary_link.get("bank_tx_id")) else None,
                "preview_target_id": pid_out if (primary_link and primary_link.get("bank_tx_id")) else None,
                "note": note_text,
            })

    # Sort chronologically across the entire project so both per-investor and
    # project-wide running verified balances are exact and reproducible.
    raw_entries.sort(key=lambda item: item["_sort"])
    running_project_net = ZERO
    inv_principal: dict[int, Decimal] = {}
    inv_net: dict[int, Decimal] = {}
    entries: list[dict] = []

    for item in raw_entries:
        fid = item["funding_id"]
        v_in = item.pop("_verified_in")
        v_pr = item.pop("_verified_pr_out")
        v_pd = item.pop("_verified_pd_out")
        item.pop("_sort")
        inv_principal[fid] = inv_principal.get(fid, ZERO) + v_in - v_pr
        inv_net[fid] = inv_net.get(fid, ZERO) + v_in - v_pr - v_pd
        running_project_net += v_in - v_pr - v_pd
        item["verified_inflow_delta"] = str(v_in)
        item["verified_outflow_delta"] = str(v_pr + v_pd)
        item["investor_running_principal"] = str(inv_principal[fid])
        item["investor_running_net_cash"] = str(inv_net[fid])
        item["project_running_net_cash"] = str(running_project_net)
        if funding_id is None or fid == funding_id:
            entries.append(item)

    scoped_investors = [i for i in investors if funding_id is None or i["funding_id"] == funding_id]
    sum_dec = lambda key: sum((Decimal(i[key]) for i in scoped_investors), ZERO)
    verified_in_total = sum_dec("verified_inflow")
    pr_verified_total = sum_dec("principal_return_verified")
    pd_verified_total = sum_dec("profit_distribution_verified")
    pr_planned_total = sum_dec("principal_return_planned")
    pd_planned_total = sum_dec("profit_distribution_planned")
    verified_out_total = pr_verified_total + pd_verified_total
    pending_out_total = max(pr_planned_total - pr_verified_total, ZERO) + max(pd_planned_total - pd_verified_total, ZERO)

    # Project-wide pooled funding totals (always across all investors so each investor's
    # contribution ratio and pooled expense usage remain accurate even when filtering).
    all_committed_total = sum((Decimal(i["committed_amount"]) for i in investors), ZERO)
    all_verified_in_total = sum((Decimal(i["verified_inflow"]) for i in investors), ZERO)
    all_verified_out_total = sum((Decimal(i["verified_outflow"]) for i in investors), ZERO)
    all_pool_net_cash = all_verified_in_total - all_verified_out_total

    # Read-only project expense & verified operating cash usage so multiple investors can
    # inspect how the pooled funds are being spent across categories and individual expenses.
    from .router import expense_rows, payment_rows

    project_expenses = expense_rows(db, project.id) if db is not None else []
    project_payments = payment_rows(db, project.id) if db is not None else []
    referenced_payment_ids: set[int] = set()
    for exp in project_expenses:
        for pid_ref in exp.get("payment_ids") or []:
            referenced_payment_ids.add(int(pid_ref))
        if exp.get("payment_id") is not None:
            referenced_payment_ids.add(int(exp["payment_id"]))

    verified_operating_inflow = ZERO
    unlinked_outflow_payments = ZERO
    for pay in project_payments:
        if pay.get("finance_state") != "verified":
            continue
        amt = Decimal(str(pay.get("verified_amount") or "0"))
        if pay.get("direction") == "in":
            verified_operating_inflow += amt
        elif pay.get("direction") == "out" and int(pay["id"]) not in referenced_payment_ids:
            unlinked_outflow_payments += amt

    exp_total = ZERO
    pf_exp_total = ZERO
    comp_exp_total = ZERO
    emp_exp_total = ZERO
    other_exp_total = ZERO
    verified_cash_paid_total = ZERO
    pf_verified_paid = ZERO
    self_paid_total = ZERO
    unpaid_total = ZERO
    cat_map: dict[str, dict] = {}
    expense_items: list[dict] = []

    def _pct(num: Decimal, denom: Decimal) -> str | None:
        if denom <= ZERO:
            return None
        return str((num * Decimal("100") / denom).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

    for exp in project_expenses:
        amt = Decimal(str(exp.get("amount") or "0"))
        paid_cash = Decimal(str(exp.get("paid_amount") or "0"))
        self_paid = Decimal(str(exp.get("self_paid_amount") or "0"))
        unpaid = Decimal(str(exp.get("unpaid_amount") or "0"))
        payer_type = str(exp.get("payer_type") or "other")

        exp_pf = ZERO
        exp_comp = ZERO
        exp_emp = ZERO
        exp_other = ZERO
        exp_pf_paid = ZERO

        if payer_type == "mixed":
            for split in exp.get("payer_splits") or []:
                s_amt = Decimal(str(split.get("amount") or "0"))
                s_type = str(split.get("payer_type") or "other")
                if s_type == "project_fund":
                    exp_pf += s_amt
                    exp_pf_paid += sum(
                        (Decimal(str(l.get("amount") or "0")) for l in (split.get("finance_links") or []) if l.get("state") == "verified"),
                        ZERO,
                    )
                elif s_type == "company":
                    exp_comp += s_amt
                elif s_type == "employee":
                    exp_emp += s_amt
                else:
                    exp_other += s_amt
        elif payer_type == "project_fund":
            exp_pf = amt
            exp_pf_paid = paid_cash
        elif payer_type == "company":
            exp_comp = amt
        elif payer_type == "employee":
            exp_emp = amt
        else:
            exp_other = amt

        exp_total += amt
        pf_exp_total += exp_pf
        comp_exp_total += exp_comp
        emp_exp_total += exp_emp
        other_exp_total += exp_other
        verified_cash_paid_total += paid_cash
        pf_verified_paid += exp_pf_paid
        self_paid_total += self_paid
        unpaid_total += unpaid

        cat_key = str(exp.get("category") or "other")
        c_row = cat_map.setdefault(cat_key, {
            "category": cat_key,
            "count": 0,
            "total_amount": ZERO,
            "project_fund_amount": ZERO,
            "company_amount": ZERO,
            "employee_amount": ZERO,
            "other_amount": ZERO,
            "verified_paid_amount": ZERO,
            "self_paid_amount": ZERO,
            "unpaid_amount": ZERO,
        })
        c_row["count"] += 1
        c_row["total_amount"] += amt
        c_row["project_fund_amount"] += exp_pf
        c_row["company_amount"] += exp_comp
        c_row["employee_amount"] += exp_emp
        c_row["other_amount"] += exp_other
        c_row["verified_paid_amount"] += paid_cash
        c_row["self_paid_amount"] += self_paid
        c_row["unpaid_amount"] += unpaid

        inv_nos = [str(ref.get("invoice_no")) for ref in (exp.get("invoice_references") or []) if ref.get("invoice_no")]
        bank_refs: list[str] = []
        for link in exp.get("finance_links") or []:
            ref_code = link.get("bank_reference") or link.get("reference")
            if ref_code and str(ref_code) not in bank_refs:
                bank_refs.append(str(ref_code))

        expense_items.append({
            "expense_id": int(exp["id"]),
            "incurred_on": str(exp.get("incurred_on") or "")[:10],
            "category": cat_key,
            "description": exp.get("description") or "",
            "payer_type": payer_type,
            "payer_user_name": exp.get("payer_user_name"),
            "contract_id": exp.get("contract_id"),
            "contract_no": exp.get("contract_no"),
            "contract_name": exp.get("contract_name"),
            "session_id": exp.get("session_id"),
            "amount": str(amt),
            "project_fund_amount": str(exp_pf),
            "paid_amount": str(paid_cash),
            "self_paid_amount": str(self_paid),
            "unpaid_amount": str(unpaid),
            "finance_state": exp.get("finance_state") or "unmatched",
            "reference_state": exp.get("reference_state") or "pending",
            "invoice_nos": inv_nos,
            "bank_references": bank_refs,
            "note": exp.get("note") or "",
        })

    # Attach informational contribution ratio & pro-rata reference expense share per investor.
    # Explicitly informational only: does NOT replace protocol-based settlement or GL profit.
    for inv in investors:
        inv_committed = Decimal(inv["committed_amount"])
        inv_verified = Decimal(inv["verified_inflow"])
        inv["committed_share_pct"] = _pct(inv_committed, all_committed_total)
        inv["verified_share_pct"] = _pct(inv_verified, all_verified_in_total)
        if all_verified_in_total > ZERO:
            ratio = inv_verified / all_verified_in_total
            inv["reference_expense_share"] = str((exp_total * ratio).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))
            inv["reference_verified_paid_share"] = str(((verified_cash_paid_total + unlinked_outflow_payments) * ratio).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))
            inv["reference_project_fund_expense_share"] = str((pf_exp_total * ratio).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))
        else:
            inv["reference_expense_share"] = None
            inv["reference_verified_paid_share"] = None
            inv["reference_project_fund_expense_share"] = None

    by_category = sorted(cat_map.values(), key=lambda row: (-row["total_amount"], row["category"]))
    by_category_out = [
        {
            "category": row["category"],
            "count": row["count"],
            "total_amount": str(row["total_amount"]),
            "project_fund_amount": str(row["project_fund_amount"]),
            "company_amount": str(row["company_amount"]),
            "employee_amount": str(row["employee_amount"]),
            "other_amount": str(row["other_amount"]),
            "verified_paid_amount": str(row["verified_paid_amount"]),
            "self_paid_amount": str(row["self_paid_amount"]),
            "unpaid_amount": str(row["unpaid_amount"]),
            "share_of_expense_pct": _pct(row["total_amount"], exp_total),
            "share_of_funding_pct": _pct(row["total_amount"], all_verified_in_total),
        }
        for row in by_category
    ]

    total_verified_out_spend = verified_cash_paid_total + unlinked_outflow_payments

    return {
        "project": {
            "id": project.id,
            "project_no": project.project_no,
            "name": project.name,
            "entity_id": project.entity_id,
            "status": project.status,
            "currency": project.budget_currency,
        },
        "filter_funding_id": funding_id,
        "totals": {
            "investor_count": len(scoped_investors),
            "committed_amount": str(sum_dec("committed_amount")),
            "verified_inflow": str(verified_in_total),
            "verified_outstanding": str(sum_dec("verified_outstanding")),
            "manual_receipt_amount": str(sum_dec("manual_receipt_amount")),
            "principal_return_planned": str(pr_planned_total),
            "principal_return_verified": str(pr_verified_total),
            "remaining_principal": str(sum_dec("remaining_principal")),
            "profit_distribution_planned": str(pd_planned_total),
            "profit_distribution_verified": str(pd_verified_total),
            "verified_outflow": str(verified_out_total),
            "planned_pending_outflow": str(pending_out_total),
            "verified_net_cash": str(verified_in_total - verified_out_total),
            "accounting_currency": base_summary["accounting_currency"],
            "accounting_profit": base_summary["accounting_profit"],
            "profit_limit": base_summary["profit_limit"],
            "unallocated_profit_limit": base_summary["unallocated_profit_limit"],
            "entry_count": len(entries),
            "verified_entry_count": sum(1 for e in entries if e["state"] == "verified"),
            "pending_entry_count": sum(1 for e in entries if e["state"] == "unmatched"),
            "review_entry_count": sum(1 for e in entries if e["state"] == "invalid"),
            "manual_entry_count": sum(1 for e in entries if e["state"] == "manual_unverified"),
        },
        "expense_usage": {
            "summary": {
                "currency": project.budget_currency,
                "expense_count": len(expense_items),
                "expense_total": str(exp_total),
                "project_fund_expense_total": str(pf_exp_total),
                "company_expense_total": str(comp_exp_total),
                "employee_expense_total": str(emp_exp_total),
                "other_expense_total": str(other_exp_total),
                "verified_cash_paid_total": str(verified_cash_paid_total),
                "project_fund_verified_paid": str(pf_verified_paid),
                "self_paid_total": str(self_paid_total),
                "unpaid_total": str(unpaid_total),
                "unlinked_outflow_payments": str(unlinked_outflow_payments),
                "total_verified_spend": str(total_verified_out_spend),
                "verified_operating_inflow": str(verified_operating_inflow),
                "total_pool_verified_inflow": str(all_verified_in_total),
                "total_pool_net_cash": str(all_pool_net_cash),
                "pool_remaining_after_project_fund_expenses": str(all_pool_net_cash - pf_verified_paid),
                "pool_remaining_after_all_verified_expenses": str(all_pool_net_cash - total_verified_out_spend),
                "project_total_cash_balance": str(all_pool_net_cash + verified_operating_inflow - total_verified_out_spend),
                "expense_to_funding_ratio_pct": _pct(exp_total, all_verified_in_total),
                "paid_to_funding_ratio_pct": _pct(total_verified_out_spend, all_verified_in_total),
            },
            "by_category": by_category_out,
            "items": expense_items,
        },
        "issues": base_summary["issues"],
        "investors": investors,
        "entries": entries,
    }


def bind_party(db,user,funding_id,payload):
    from .router import audit, as_dict
    fin.require_finance(user)
    f,p=fin.target_record(db,"funding",funding_id,True)
    fin.guard_project(p)
    party(db,p,payload.party_id)
    if f.investor_party_id==payload.party_id:return {"id":f.id}
    if f.investor_party_id or rows(db,p.id,f.id):
        fin.fail("FUNDING_PARTY_LOCKED","合作人已绑定或有结算历史，不可直接更换")
    before=as_dict(f)
    f.investor_party_id=payload.party_id
    # Existing receipts must already identify this same party. No guessed assignments.
    if any(v["state"]!="verified" for v in fin.enrich(db,"funding",f,p,{})["finance_links"]):
        fin.fail("FUNDING_PARTY_MISMATCH","已有到账核算往来单位不一致，请财务先核对或解除来源")
    audit(db,user,"exhibition.funding.bind_party","exhibition_funding",f.id,before=before,after=as_dict(f))
    db.commit()
    return {"id":f.id}


def create(db,user,funding_id,payload):
    from .router import audit, as_dict
    fin.require_finance(user)
    f,p=fin.target_record(db,"funding",funding_id,True)
    fin.guard_project(p)
    if not payload.reason.strip():fin.fail("REASON_REQUIRED","请填写合作协议和金额确认依据",422)
    record=Payout(funding_id=f.id,project_id=p.id,kind=payload.kind,amount=payload.amount,
        planned_on=payload.planned_on,reason=payload.reason.strip(),created_by=user.id)
    validate_payout(db,p,record,new=True)
    db.add(record);db.flush()
    audit(db,user,"exhibition.payout.create","exhibition_funding_payout",record.id,after=as_dict(record))
    db.commit()
    return {"id":record.id}


def cancel(db,user,payout_id,payload):
    from .router import audit, as_dict
    fin.require_finance(user)
    row,p=fin.target_record(db,"payout",payout_id,True)
    fin.guard_project(p)
    if row.cancelled_at:return {"cancelled":True}
    if not payload.reason.strip():fin.fail("REASON_REQUIRED","请填写取消原因",422)
    if fin.active_links(db,"payout",row.id):fin.fail("PAYOUT_LINKED","请先解除财务关联，不能直接取消已匹配的计划")
    before=as_dict(row)
    row.cancelled_at=datetime.now(timezone.utc);row.cancelled_by=user.id;row.cancel_reason=payload.reason.strip()
    audit(db,user,"exhibition.payout.cancel","exhibition_funding_payout",row.id,before=before,after=as_dict(row))
    db.commit()
    return {"cancelled":True}


def validate_project_close(db,p,accounting):
    """Both ordinary and cooperation meetings use identical financial checks."""
    if not db.execute(select(ExhibitionContract.id).where(ExhibitionContract.project_id==p.id,
        ExhibitionContract.contract_role=="income_main",ExhibitionContract.status.in_(["signed","performing","completed"]))).first():
        fin.fail("PROJECT_MAIN_INCOME_REQUIRED","项目结清前须有有效上游收入主合同")
    # No "settled" state while business payment references still await finance,
    # or expense has missing invoice / payment (self-paid is a legitimate exception).
    from . import expense_references as refs
    payments=db.execute(select(ExhibitionPayment).where(ExhibitionPayment.project_id==p.id)).scalars()
    if any(fin.enrich(db,"payment",r,p,{})["finance_state"]!="verified" for r in payments):
        fin.fail("PROJECT_PAYMENT_PENDING","项目仍有未核对收付款，请先完成财务核对")
    expenses=db.execute(select(ExhibitionExpense).where(ExhibitionExpense.project_id==p.id)).scalars()
    if any(refs.decorate(db,r,p,fin.enrich(db,"expense",r,p,{}))["reference_state"] not in {"complete","self_paid"} for r in expenses):
        fin.fail("PROJECT_EXPENSE_PENDING","项目仍有发票、付款或报销待核验的支出，请先处理")
    reconciliation=operating_report.reconciliations(db,p)
    if reconciliation["issues"]["void_claim"] or reconciliation["issues"]["unmatched_invoice"]:
        fin.fail("PROJECT_INVOICE_PENDING","项目仍有作废或未归纳发票，请先处理")
    if reconciliation["issues"]["inactive_contract"]:
        fin.fail("PROJECT_INACTIVE_CONTRACT","未生效或终止的合同仍有收付款或发票，须先完成合同及财务复核")
    if accounting["profit"] is None:fin.fail("PROJECT_PROFIT_UNCONFIRMED","总账尚无项目损益，不能最终结算")
    return reconciliation


def has_contract_gaps(reconciliation):
    return any(Decimal(row[k])!=ZERO for row in reconciliation["contract_totals"].values()
        for k in ("payment_remaining","payment_excess","invoice_remaining","invoice_excess"))


def close_ordinary(db,user,project_id,payload):
    from .router import audit, as_dict, ensure_edit
    fin.require_finance(user)
    p=db.execute(select(ExhibitionProject).where(ExhibitionProject.id==project_id).with_for_update()).scalar_one_or_none()
    if not p:fin.fail("PROJECT_NOT_FOUND","会议项目不存在",404)
    ensure_edit(db,user,p,"funding")
    fin.guard_project(p)
    if not payload.reason.strip():fin.fail("REASON_REQUIRED","请填写最终结算依据",422)
    if db.execute(select(ExhibitionFunding.id).where(ExhibitionFunding.project_id==p.id)).first():
        fin.fail("USE_FUNDING_SETTLEMENT","有合作资金的会议须走合作资金最终结算")
    accounting=operating_report.accounting(db,p,None)
    reconciliation=validate_project_close(db,p,accounting)
    if has_contract_gaps(reconciliation) and not payload.accept_remaining:
        fin.fail("CONTRACT_GAP_CONFIRMATION","合同仍有差额，请按合同变更或结算协议明确说明并确认")
    before=as_dict(p);p.status="settled"
    audit(db,user,"exhibition.project.settle","exhibition_project",p.id,before=before,
        after={"project":as_dict(p),"accounting":accounting,"contract_totals":reconciliation["contract_totals"],
               "reason":payload.reason.strip(),"accept_remaining":payload.accept_remaining})
    db.commit()
    return {"settled":True}


def close(db,user,project_id,payload):
    from .router import audit, as_dict, ensure_edit
    fin.require_finance(user)
    p=db.execute(select(ExhibitionProject).where(ExhibitionProject.id==project_id).with_for_update()).scalar_one_or_none()
    if not p:fin.fail("PROJECT_NOT_FOUND","会议项目不存在",404)
    ensure_edit(db,user,p,"funding")
    fin.guard_project(p)
    if not payload.reason.strip():fin.fail("REASON_REQUIRED","请填写最终结算依据",422)
    s=summary(db,p)
    if not s["funding_count"]:fin.fail("NO_FUNDING","无合作资金记录，请按普通项目结清")
    if s["issues"]:fin.fail("FUNDING_SETTLEMENT_PENDING","；".join(s["issues"])[:500])
    reconciliation=validate_project_close(db,p,{"profit":s["accounting_profit"]})
    if (Decimal(s["remaining_principal"])!=ZERO or Decimal(s["verified_outstanding"])!=ZERO) and not payload.accept_remaining:
        fin.fail("FUNDING_REMAINDER_CONFIRMATION","未退本金或未到账认缴须依据协议明确确认其处理，不默认全部归还")
    if has_contract_gaps(reconciliation) and not payload.accept_remaining:
        fin.fail("CONTRACT_GAP_CONFIRMATION","合同仍有差额，请按合同变更或结算协议明确说明并确认")
    before=as_dict(p);p.status="settled"
    audit(db,user,"exhibition.funding.settle","exhibition_project",p.id,before=before,
        after={"project":as_dict(p),"confirmed":s,"contract_totals":reconciliation["contract_totals"],"reason":payload.reason.strip(),"accept_remaining":payload.accept_remaining})
    db.commit()
    return {"settled":True}
