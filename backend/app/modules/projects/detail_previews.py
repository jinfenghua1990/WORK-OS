"""Scoped read-only previews of existing finance facts; never exposes another project."""
from sqlalchemy import select, or_
from app.core.errors import AppError
from app.modules.business_bridge.models import alloc, classify
from app.modules.foundation.models import Entity
from app.modules.treasury.models import BankTransaction, Invoice
from app.modules.treasury import invoice_preview, service as treasury
from .models import ExhibitionTargetLink, ExhibitionCostTarget
from . import finance_links as fin
from . import expense_references as refs
from . import cost_claims as costs


def fail():
    raise AppError("PREVIEW_NOT_FOUND","原始记录不在当前业务归属或已失效",status_code=404)


def invoice_payload(db,storage,invoice,net,tax):
    # Business line allocation can be only part of a tax invoice. Do not leak
    # other lines or fabricate a whole tax invoice from a partial share.
    if net!=invoice.amount_excl_tax or tax!=invoice.tax_amount:
        return {"scope_only":True,"invoice_no":invoice.invoice_no,"issue_date":invoice.issue_date.isoformat(),
            "counterparty_name":invoice.counterparty_name,"direction":invoice.direction,
            "currency":invoice.currency_code,"net":str(net),"tax":str(tax),"total":str(net+tax)}
    return {"scope_only":False,"preview":invoice_preview.build(db,storage,invoice,db.get(Entity,invoice.entity_id))}


def project_invoice(db,storage,user,project_id,claim_id):
    from .router import get_project, ensure_view
    project=get_project(db,project_id)
    ensure_view(db,user,project)
    row=db.execute(select(Invoice,classify.c.net,classify.c.tax).select_from(classify)
        .join(alloc,alloc.c.id==classify.c.allocation_id).join(Invoice,Invoice.id==alloc.c.invoice_id)
        .join(ExhibitionTargetLink,ExhibitionTargetLink.target_id==classify.c.target_id)
        .where(classify.c.id==claim_id,ExhibitionTargetLink.project_id==project.id,
            classify.c.active.is_(True),alloc.c.active.is_(True),Invoice.entity_id==project.entity_id,
            alloc.c.business_line_id==project.business_line_id)).first()
    if not row:fail()
    return invoice_payload(db,storage,*row)


def cost_invoice(db,storage,user,claim_id):
    row=db.execute(select(Invoice,classify.c.net,classify.c.tax,ExhibitionCostTarget)
        .select_from(classify).join(alloc,alloc.c.id==classify.c.allocation_id)
        .join(Invoice,Invoice.id==alloc.c.invoice_id)
        .join(ExhibitionCostTarget,ExhibitionCostTarget.target_id==classify.c.target_id)
        .where(classify.c.id==claim_id,classify.c.active.is_(True),alloc.c.active.is_(True),
            Invoice.entity_id==ExhibitionCostTarget.entity_id,alloc.c.business_line_id==ExhibitionCostTarget.business_line_id)).first()
    if not row:fail()
    invoice,net,tax,target=row
    costs.context(db,user,target.entity_id)
    costs.check_target_access(db,user,target.target_id)
    return invoice_payload(db,storage,invoice,net,tax)


def pool_invoice(db,storage,user,allocation_id):
    from .router import find_line
    from app.modules.business_bridge.router import check_scope
    line=find_line(db,"exhibition")
    row=db.execute(select(Invoice,alloc.c.net,alloc.c.tax).select_from(alloc)
        .join(Invoice,Invoice.id==alloc.c.invoice_id)
        .where(alloc.c.id==allocation_id,alloc.c.active.is_(True),alloc.c.business_line_id==line.id,
            Invoice.direction.in_(("input","output")),or_(Invoice.is_red.is_(False),Invoice.original_invoice_id.is_not(None)),
            ~select(classify.c.id).where(classify.c.allocation_id==alloc.c.id,classify.c.active.is_(True)).exists())).first()
    if not row:fail()
    invoice,net,tax=row
    check_scope(db,user,invoice.entity_id,line.id)
    return invoice_payload(db,storage,invoice,net,tax)


def expense_invoice(db,storage,user,expense_id,claim_id):
    expense,project=refs.scope(db,user,expense_id)
    row=next((r for r in refs.linked_claims(db,expense,project)
        if r["claim_id"]==claim_id and r["claim_active"] and r["allocation_active"]),None)
    if not row:fail()
    invoice=db.get(Invoice,row["invoice_id"])
    if not invoice:fail()
    return invoice_payload(db,storage,invoice,row["net"],row["tax"])


def bank(db,user,kind,target_id,bank_id,storage=None):
    if kind=="expense":
        target,project=refs.scope(db,user,target_id)
    else:
        from .router import ensure_view
        target,project=fin.target_record(db,kind,target_id)
        ensure_view(db,user,project)
    # Include direct bank links (even if flagged invalid for finance review) and
    # verified 1:1 reimbursement bank links, never a guessed batch refund.
    data=fin.enrich(db,kind,target,project,{})
    links=data["finance_links"]
    if not any(
        link.get("bank_tx_id")==bank_id
        and (
            link["state"] in {"verified","reimbursed"}
            or (not link.get("inherited_payment") and link.get("source_id")==bank_id)
        )
        for link in links
    ):
        fail()
    tx=db.get(BankTransaction,bank_id)
    entity_id=target.entity_id if kind=="expense" else project.entity_id
    if not tx or tx.entity_id!=entity_id:
        fail()
    result=treasury.serialize_bank_transactions(db,[tx],storage)[0].model_dump()
    # Never hand out a whole bank statement via a project-level preview.
    result.pop("evidence_file_id",None)
    result.pop("import_batch_id",None)
    return result
