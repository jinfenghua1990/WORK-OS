"""One expense row links original invoice claim, finance payment and optional contract."""
from pydantic import BaseModel, Field
from sqlalchemy import select, or_

from app.core.errors import AppError
from app.modules.business_bridge.models import alloc, classify
from app.modules.treasury.models import Invoice
from .models import (ExhibitionContract, ExhibitionCostClaim, ExhibitionCostTarget, ExhibitionExpense,
                     ExhibitionInvoiceLink, ExhibitionPayment, ExhibitionTargetLink)
from . import finance_links as fin


class ReferencesIn(BaseModel):
    claim_id: int | None = Field(default=None,gt=0)
    contract_id: int | None = Field(default=None,gt=0)
    payment_id: int | None = Field(default=None,gt=0)


def fail(code, message, status=409):
    raise AppError(code, message, status_code=status)


def scope(db, user, expense_id, write=False):
    from .router import ensure_edit, ensure_team_edit, ensure_view
    expense, project = fin.target_record(db, "expense", expense_id, lock=write)
    if write:
        fin.guard_project(project)
        if project:
            ensure_edit(db,user,project,"expense")
        else:
            ensure_team_edit(db,user,expense.entity_id,expense.business_line_id)
    elif project:
        ensure_view(db,user,project)
    else:
        from .router import FINANCE_ROLES, AUDIT_ROLES, line_grants
        if not ("owner" in user.roles or user.roles & (FINANCE_ROLES|AUDIT_ROLES) or
                ("ops_clerk" in user.roles and (expense.entity_id,expense.business_line_id) in line_grants(db,user.id))):
            fail("FORBIDDEN","无权查看此费用",403)
    return expense,project


def query_claims(expense, project):
    entity,line,pid,currency=fin.scope_values(expense,project)
    query=(select(classify.c.id.label("claim_id"),Invoice.id.label("invoice_id"),Invoice.invoice_no,
        Invoice.issue_date,Invoice.counterparty_name,Invoice.currency_code.label("currency"),Invoice.tax_status,
        Invoice.direction,Invoice.is_red,classify.c.net,classify.c.tax,
        (classify.c.net+classify.c.tax).label("total"),classify.c.active.label("claim_active"),
        alloc.c.active.label("allocation_active"),ExhibitionInvoiceLink.expense_id,ExhibitionInvoiceLink.contract_id)
        .select_from(classify).join(alloc,alloc.c.id==classify.c.allocation_id)
        .join(Invoice,Invoice.id==alloc.c.invoice_id)
        .outerjoin(ExhibitionInvoiceLink,ExhibitionInvoiceLink.claim_id==classify.c.id)
        .where(Invoice.entity_id==entity,alloc.c.business_line_id==line,Invoice.currency_code==currency))
    if project:
        query=query.join(ExhibitionTargetLink,ExhibitionTargetLink.target_id==classify.c.target_id).where(
            ExhibitionTargetLink.project_id==pid)
    else:
        # Public team expenses cannot acquire someone else's private personal archive.
        query=query.join(ExhibitionCostTarget,ExhibitionCostTarget.target_id==classify.c.target_id).join(
            ExhibitionCostClaim,ExhibitionCostClaim.claim_id==classify.c.id).where(
            ExhibitionCostTarget.entity_id==entity,ExhibitionCostTarget.business_line_id==line,
            ExhibitionCostTarget.kind=="team",
            ExhibitionCostClaim.payer_type==expense.payer_type)
        if expense.payer_type=="employee":
            query=query.where(ExhibitionCostClaim.payer_user_id==expense.payer_user_id,
                ExhibitionCostClaim.reimbursement_intent==expense.reimbursement_status)
    return query


def valid_claim(row, expense):
    return (row["claim_active"] and row["allocation_active"] and row["direction"]=="input"
            and not row["is_red"] and row["tax_status"]!="void" and row["total"]==expense.amount)


def plain(row):
    from .router import plain as convert
    return {key:convert(val) for key,val in row.items()}


def linked_claims(db,expense,project):
    return db.execute(query_claims(expense,project).where(ExhibitionInvoiceLink.expense_id==expense.id)
        .order_by(classify.c.id)).mappings().all()


def decorate(db,expense,project,data):
    rows=linked_claims(db,expense,project)
    # Existing inactive or incompatible bindings remain visible, not silently cleared.
    link_count=db.execute(select(ExhibitionInvoiceLink.id).where(ExhibitionInvoiceLink.expense_id==expense.id)).scalars().all()
    valid=[r for r in rows if valid_claim(r,expense)]
    data["invoice_references"]=[plain(r) for r in rows]
    data["invoice_state"]="matched" if len(link_count)==len(valid)==1 else "missing" if not link_count else "review"
    contract=db.get(ExhibitionContract,expense.contract_id) if expense.contract_id else None
    data["contract_no"]=contract.contract_no if contract else None
    data["contract_name"]=contract.name if contract else None
    links=data.get("finance_links",[])
    verified=next((x for x in links if x["state"] in {"verified","reimbursed"} and x.get("bank_tx_id")),None)
    data["bank_reference"]=(verified.get("bank_reference") or verified.get("reference")) if verified else None
    data["bank_tx_id"]=verified.get("bank_tx_id") if verified else None
    data["reference_state"]=("complete" if data["invoice_state"]=="matched" and verified else
        "review" if data["invoice_state"]=="review" or data.get("finance_state")=="invalid" else
        "batch_review" if data["invoice_state"]=="matched" and any(x.get("bank_batch") for x in links) else
        "self_paid" if data["invoice_state"]=="matched" and expense.payer_type=="employee" and expense.reimbursement_status=="self_paid" else "pending")
    return data


def candidates(db,user,expense_id):
    expense,project=scope(db,user,expense_id)
    result=[]
    for row in db.execute(query_claims(expense,project).where(
        classify.c.active.is_(True),alloc.c.active.is_(True),Invoice.direction=="input",
        Invoice.is_red.is_(False),Invoice.tax_status!="void",classify.c.net+classify.c.tax==expense.amount,
        or_(ExhibitionInvoiceLink.expense_id.is_(None),ExhibitionInvoiceLink.expense_id==expense.id))
        .order_by(Invoice.issue_date.desc(),classify.c.id.desc()).limit(200)).mappings():
        result.append(plain(row))
    contracts=[]
    payments=[]
    if project:
        contracts=[{"id":c.id,"contract_no":c.contract_no,"name":c.name} for c in db.execute(
            select(ExhibitionContract).where(ExhibitionContract.project_id==project.id,
                 ExhibitionContract.direction=="expense").order_by(ExhibitionContract.id)).scalars()]
        if expense.payer_type!="employee" and user.roles & fin.FINANCE:
            used=select(ExhibitionExpense.payment_id).where(ExhibitionExpense.payment_id.is_not(None),
                ExhibitionExpense.id!=expense.id)
            for payment in db.execute(select(ExhibitionPayment).where(ExhibitionPayment.project_id==project.id,
                ExhibitionPayment.direction=="out",ExhibitionPayment.amount==expense.amount,
                ExhibitionPayment.id.not_in(used))).scalars():
                info=fin.enrich(db,"payment",payment,project,{})
                if info["finance_state"]=="verified":
                    payments.append({"id":payment.id,"contract_id":payment.contract_id,"date":payment.paid_on.isoformat(),
                        "counterparty":payment.counterparty,"bank_reference":info["finance_links"][0].get("reference")})
    return {"invoices":result,"contracts":contracts,"payments":payments}


def set_invoice(db,user,expense,project,claim_id,contract_id):
    # All writers use the expense row lock. The canonical claim has a unique link.
    existing=db.execute(select(ExhibitionInvoiceLink).where(
        ExhibitionInvoiceLink.expense_id==expense.id).with_for_update()).scalars().all()
    if len(existing)==1 and existing[0].claim_id==claim_id:
        return
    if existing and (fin.active_links(db,"expense",expense.id) or expense.payment_id):
        fail("EXPENSE_REFERENCE_IN_USE","先解除已核对财务关联，才能更换发票")
    if claim_id is None:
        for item in existing:db.delete(item)
        return
    row=db.execute(query_claims(expense,project).where(classify.c.id==claim_id)).mappings().first()
    if not row or not valid_claim(row,expense):
        fail("EXPENSE_INVOICE_MISMATCH","请选择同主体、同归属、同币种、等额的有效取得发票")
    if row["expense_id"] not in (None,expense.id):
        fail("EXPENSE_INVOICE_USED","发票已关联另一条支出")
    if row["contract_id"] is not None and row["contract_id"]!=contract_id:
        fail("EXPENSE_CONTRACT_MISMATCH","该发票已归入合同，请选择同一合同")
    # Serialize with finance allocation/release on the original invoice family.
    from app.modules.business_bridge.router import lock_invoice_families
    lock_invoice_families(db,[row["invoice_id"]])
    db.execute(select(classify.c.id).where(classify.c.id==claim_id).with_for_update()).first()
    row=db.execute(query_claims(expense,project).where(classify.c.id==claim_id)).mappings().first()
    if not row or not valid_claim(row,expense):
        fail("EXPENSE_INVOICE_MISMATCH","发票已变化，请重新核对")
    link=db.execute(select(ExhibitionInvoiceLink).where(ExhibitionInvoiceLink.claim_id==claim_id).with_for_update()).scalar_one_or_none()
    if link and link.project_id!=expense.project_id:
        fail("EXPENSE_INVOICE_SCOPE","发票关联不属于本费用范围")
    if link and link.expense_id not in (None,expense.id):
        fail("EXPENSE_INVOICE_USED","发票已关联另一条支出")
    if link and link.contract_id is not None and link.contract_id!=contract_id:
        fail("EXPENSE_CONTRACT_MISMATCH","发票合同已变化，请重新核对")
    for item in existing:
        if item.claim_id!=claim_id:db.delete(item)
    if link:
        link.contract_id=None
        link.expense_id=expense.id
    else:
        db.add(ExhibitionInvoiceLink(project_id=expense.project_id,claim_id=claim_id,expense_id=expense.id,
            note="支出明细关联",created_by=user.id))


def save(db,user,expense_id,payload):
    from .router import audit, as_dict
    expense,project=scope(db,user,expense_id,True)
    before=as_dict(expense)
    old_claims=[r.claim_id for r in db.execute(select(ExhibitionInvoiceLink).where(
        ExhibitionInvoiceLink.expense_id==expense.id)).scalars()]
    fields=payload.model_fields_set
    contract_id=payload.contract_id if "contract_id" in fields else expense.contract_id
    payment_id=payload.payment_id if "payment_id" in fields else expense.payment_id
    if contract_id:
        contract=db.get(ExhibitionContract,contract_id)
        if not project or not contract or contract.project_id!=project.id or contract.direction!="expense":
            fail("EXPENSE_CONTRACT_SCOPE","只能选择本会议的支出合同")
    if payment_id!=expense.payment_id:
        fin.require_finance(user)
        if fin.active_links(db,"expense",expense.id):
            fail("EXPENSE_PAYMENT_EXISTS","请先解除该支出已有财务关联")
    if payment_id:
        payment=db.execute(select(ExhibitionPayment).where(ExhibitionPayment.id==payment_id).with_for_update()).scalar_one_or_none()
        if (not project or not payment or payment.project_id!=project.id or payment.direction!="out" or
                expense.payer_type=="employee" or payment.amount!=expense.amount or payment.contract_id!=contract_id):
            fail("EXPENSE_PAYMENT_SCOPE","收付款必须属于本会议、同合同（或均无合同）、等额且为付款")
        if db.execute(select(ExhibitionExpense.id).where(ExhibitionExpense.payment_id==payment_id,ExhibitionExpense.id!=expense.id)).first():
            fail("EXPENSE_PAYMENT_USED","该付款已关联其他支出")
        if payment_id!=expense.payment_id and fin.enrich(db,"payment",payment,project,{})["finance_state"]!="verified":
            fail("EXPENSE_PAYMENT_UNVERIFIED","只允许引用有效财务核对的付款")
    if "claim_id" in fields:
        set_invoice(db,user,expense,project,payload.claim_id,contract_id)
    expense.contract_id=contract_id
    expense.payment_id=payment_id
    audit(db,user,"exhibition.expense.references","exhibition_expense",expense.id,
          before={**before,"claim_ids":old_claims},after={**as_dict(expense),"requested":payload.model_dump(exclude_unset=True)})
    db.commit()
    return decorate(db,expense,project,fin.enrich(db,"expense",expense,project,as_dict(expense)))
