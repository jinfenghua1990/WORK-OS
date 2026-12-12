"""One expense row links an original invoice claim, whole payments and optional contract."""
from decimal import Decimal
from pydantic import BaseModel, Field
from sqlalchemy import select, or_

from app.core.errors import AppError
from app.modules.business_bridge.models import alloc, classify
from app.modules.treasury.models import Invoice
from .models import (ExhibitionContract, ExhibitionCostClaim, ExhibitionCostTarget, ExhibitionExpense,
                     ExhibitionExpensePayerSplit, ExhibitionInvoiceLink, ExhibitionPayment, ExhibitionTargetLink, ExhibitionExpensePaymentRef)
from . import finance_links as fin
from .conference_verification import verify


class ReferencesIn(BaseModel):
    claim_id: int | None = Field(default=None,gt=0)
    contract_id: int | None = Field(default=None,gt=0)
    payment_id: int | None = Field(default=None,gt=0)
    payment_ids: list[int] | None = Field(default=None,max_length=100)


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


def payment_tracking(expense,data,links,verified,self_paid_override=None):
    amount=expense.amount
    paid=Decimal(data.get("verified_amount","0"))
    self_paid=expense.payer_type=="employee" and expense.reimbursement_status=="self_paid"
    self_paid_amount=amount if self_paid else (self_paid_override or Decimal("0"))
    result={}
    result["paid_amount"]=str(paid)
    result["unpaid_amount"]=str(max(amount-paid-self_paid_amount,Decimal("0")))
    result["self_paid_amount"]=str(self_paid_amount)
    result["missing_invoice_amount"]=str(amount if data["invoice_state"]=="missing" else Decimal("0"))
    review=data.get("finance_state") in {"invalid","needs_review"} or paid>amount
    batch=expense.payer_type=="employee" and (any(x.get("bank_batch") for x in links) or (paid>0 and not verified))
    state=("review" if review else "self_paid" if self_paid else "batch_review" if batch else
           "paid" if paid+self_paid_amount==amount and amount>0 else "partial" if paid+self_paid_amount>0 else "unpaid")
    result["payment_state"]=state
    invoice_state=data["invoice_state"]
    if invoice_state=="review" or state=="review": follow="review"
    elif state=="batch_review": follow="batch_review"
    elif state=="self_paid": follow="self_paid" if invoice_state=="matched" else "awaiting_invoice"
    elif invoice_state=="matched" and state=="paid": follow="complete"
    elif invoice_state=="missing" and state=="paid": follow="awaiting_invoice"
    elif state=="partial": follow="partial_payment"
    elif invoice_state=="matched": follow="awaiting_payment"
    else: follow="pending"
    result["followup_state"]=follow
    # Preserve the previous generic contract for callers; only fully matched rows close.
    result["reference_state"]=follow if follow in {"complete","review","batch_review","self_paid"} else "pending"
    return result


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
    split_rows=db.execute(select(ExhibitionExpensePayerSplit).where(
        ExhibitionExpensePayerSplit.expense_id==expense.id).order_by(ExhibitionExpensePayerSplit.id)).scalars().all()
    data["payer_splits"]=[{"id":s.id,"payer_type":s.payer_type,"payer_user_id":s.payer_user_id,
        "amount":str(s.amount),"reimbursement_intent":s.reimbursement_intent,"note":s.note,
        "finance_links":[x for x in links if x.get("split_id")==s.id]} for s in split_rows]
    payer_ids={s.payer_user_id for s in split_rows if s.payer_user_id}
    if payer_ids:
        from app.modules.foundation.models import User
        names={u.id:u.display_name for u in db.execute(select(User).where(User.id.in_(payer_ids))).scalars()}
        for split in data["payer_splits"]:split["payer_user_name"]=names.get(split["payer_user_id"])
    split_self_paid=sum((s.amount for s in split_rows if s.payer_type=="employee" and s.reimbursement_intent=="self_paid"),Decimal("0"))
    verified=[x for x in links if x["state"] in {"verified","reimbursed"} and x.get("bank_tx_id")]
    data["bank_reference"]=(verified[0].get("bank_reference") or verified[0].get("reference")) if len(verified)==1 else None
    data["bank_tx_id"]=verified[0].get("bank_tx_id") if len(verified)==1 else None
    data["bank_payment_count"]=len({x["bank_tx_id"] for x in verified})
    data["payment_ids"]=fin.expense_payment_ids(db,expense)
    data.update(payment_tracking(expense,data,links,verified,split_self_paid))
    data["payment_currency"]=fin.scope_values(expense,project)[3]
    if expense.payer_type != "employee":
        data["verification"] = verify([{"invoice_id": i["invoice_id"], "counterparty": i["counterparty_name"],
            "amount": str(i["total"]), "currency": i["currency"]} for i in valid], links,
            data["payment_currency"], expected=expense.amount)
        if data["verification"]["state"] == "review":
            data["followup_state"] = data["reference_state"] = "review"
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
            selected=set(fin.expense_payment_ids(db,expense))
            for payment in db.execute(select(ExhibitionPayment).where(ExhibitionPayment.project_id==project.id,
                ExhibitionPayment.direction=="out",ExhibitionPayment.amount>0,ExhibitionPayment.amount<=expense.amount)
                .order_by(ExhibitionPayment.paid_on.desc(),ExhibitionPayment.id.desc())).scalars():
                if payment.id not in selected and fin.payment_used(db,payment.id,expense.id):continue
                info=fin.enrich(db,"payment",payment,project,{})
                if payment.id in selected or info["finance_state"]=="verified":
                    payments.append({"id":payment.id,"contract_id":payment.contract_id,"date":payment.paid_on.isoformat(),
                        "amount":str(payment.amount),"counterparty":payment.counterparty,
                        "bank_reference":info["finance_links"][0].get("reference") if info["finance_links"] else "待核对",
                        "state":info["finance_state"]})
    return {"invoices":result,"contracts":contracts,"payments":payments}


def guard_expense_advance(db, expense_id):
    from app.modules.business_bridge.router import lock_invoice_families, guard_reimbursement
    invoices = db.scalars(select(Invoice).join(alloc, alloc.c.invoice_id == Invoice.id)
        .join(classify, classify.c.allocation_id == alloc.c.id)
        .join(ExhibitionInvoiceLink, ExhibitionInvoiceLink.claim_id == classify.c.id)
        .where(ExhibitionInvoiceLink.expense_id == expense_id)).all()
    lock_invoice_families(db, [inv.id for inv in invoices])
    for inv in invoices:
        guard_reimbursement(db, inv)


def set_invoice(db,user,expense,project,claim_id,contract_id):
    # All writers use the expense row lock. The canonical claim has a unique link.
    existing=db.execute(select(ExhibitionInvoiceLink).where(
        ExhibitionInvoiceLink.expense_id==expense.id).with_for_update()).scalars().all()
    if len(existing)==1 and existing[0].claim_id==claim_id:
        return
    guard_expense_advance(db, expense.id)
    if existing and (fin.active_links(db,"expense",expense.id) or fin.expense_payment_ids(db,expense)):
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
    old_payments=fin.expense_payment_ids(db,expense)
    if "payment_id" in fields and "payment_ids" in fields:
        fail("EXPENSE_PAYMENT_FIELDS","请只传 payment_ids 或兼容字段 payment_id",422)
    if "payment_ids" in fields: payment_ids=payload.payment_ids or []
    elif "payment_id" in fields: payment_ids=[payload.payment_id] if payload.payment_id else []
    else: payment_ids=old_payments
    if any(i<=0 for i in payment_ids) or len(set(payment_ids))!=len(payment_ids):
        fail("EXPENSE_PAYMENT_IDS","付款编号无效或重复",422)
    payment_ids=sorted(payment_ids)
    if contract_id:
        contract=db.get(ExhibitionContract,contract_id)
        if not project or not contract or contract.project_id!=project.id or contract.direction!="expense":
            fail("EXPENSE_CONTRACT_SCOPE","只能选择本会议的支出合同")
    if payment_ids!=old_payments:
        fin.require_finance(user)
    if payment_ids and (not project or expense.payer_type=="employee"):
        fail("EXPENSE_PAYMENT_SCOPE","个人垫付或团队费用不能引用会议付款")
    if payment_ids:
        payments=db.execute(select(ExhibitionPayment).where(ExhibitionPayment.id.in_(payment_ids))
            .order_by(ExhibitionPayment.id)).scalars().all()
        if len(payments)!=len(payment_ids):
            fail("EXPENSE_PAYMENT_SCOPE","所选付款不存在")
        for payment in payments:
            if (payment.project_id!=project.id or payment.direction!="out" or not 0<payment.amount<=expense.amount
                    or payment.contract_id!=contract_id):
                fail("EXPENSE_PAYMENT_SCOPE","收付款必须属于本会议、同合同（或均无合同）且为有效付款")
            if fin.payment_used(db,payment.id,expense.id):
                fail("EXPENSE_PAYMENT_USED","该付款已关联其他支出")
            if payment.id not in old_payments and fin.enrich(db,"payment",payment,project,{})["finance_state"]!="verified":
                fail("EXPENSE_PAYMENT_UNVERIFIED","只允许引用有效财务核对的付款")
    if payment_ids!=old_payments and fin.reserved_expense(db,expense,payment_ids)>expense.amount:
        fail("EXPENSE_PAYMENT_OVERFLOW","关联付款累计超过支出金额")
    if "claim_id" in fields:
        set_invoice(db,user,expense,project,payload.claim_id,contract_id)
    expense.contract_id=contract_id
    if payment_ids!=old_payments:
        db.execute(ExhibitionExpensePaymentRef.__table__.delete().where(ExhibitionExpensePaymentRef.expense_id==expense.id))
        for i in payment_ids:
            db.add(ExhibitionExpensePaymentRef(expense_id=expense.id,payment_id=i,project_id=project.id))
        # Retain legacy single-reference response for older clients; new list is authoritative.
        expense.payment_id=payment_ids[0] if len(payment_ids)==1 else None
    audit(db,user,"exhibition.expense.references","exhibition_expense",expense.id,
          before={**before,"claim_ids":old_claims,"payment_ids":old_payments},after={**as_dict(expense),"payment_ids":payment_ids,"requested":payload.model_dump(exclude_unset=True)})
    db.commit()
    return decorate(db,expense,project,fin.enrich(db,"expense",expense,project,as_dict(expense)))
