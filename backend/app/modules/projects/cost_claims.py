"""Exhibition team/personal invoice archives, backed by canonical bridge claims."""
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select, insert
from app.core.errors import AppError
from app.modules.foundation.models import Entity, User
from app.modules.business_bridge.models import alloc, classify, scope, targets
from app.modules.treasury.models import Invoice, PersonalAdvanceItem, PersonalAdvance
from .models import (ExhibitionCostTarget as CostTarget, ExhibitionCostClaim as CostClaim,
                     ExhibitionFinanceLink, ExhibitionExpense)

FINANCE = {"owner","finance_approver","finance_clerk"}
Kind = Literal["team","personal"]


class CostClaimIn(BaseModel):
    entity_id: int
    kind: Kind
    person_user_id: int | None = None
    allocation_ids: list[int] = Field(min_length=1,max_length=200)
    purpose: str = Field(min_length=1,max_length=300)
    payer_type: Literal["company","project_fund","employee","other"]
    payer_user_id: int | None = None
    reimbursement_intent: Literal["none","pending","self_paid"]
    reason: str = Field(min_length=1,max_length=500)


def fail(code,message,status=409):
    raise AppError(code,message,status_code=status)


def is_finance(u):
    return bool(u.roles & FINANCE)


def can_read(u,target):
    return not target or target.kind=="team" or target.person_user_id==u.id or is_finance(u)


def check_target_access(db,u,target_id):
    target=db.get(CostTarget,target_id)
    if not can_read(u,target):
        fail("PERSONAL_COST_FORBIDDEN","无权查看或操作他人个人发票",403)
    return target


def eligible_users(db,entity_id,line_id):
    return db.execute(select(User).join(scope,scope.c.user_id==User.id).where(
        scope.c.entity_id==entity_id,scope.c.business_line_id==line_id,User.is_active.is_(True)).order_by(User.id)).scalars().all()


def ensure_recipient(db,u,entity_id,line_id,uid):
    if uid is None:
        fail("PERSON_REQUIRED","请选择个人归属人员",422)
    if uid!=u.id and "owner" not in u.roles:
        fail("PERSONAL_COST_FORBIDDEN","个人发票只能由本人领取或经营负责人分配",403)
    person=db.get(User,uid)
    if not person or not person.is_active:
        fail("PERSON_INVALID","归属人员无效",422)
    if uid!=u.id and not db.execute(select(scope.c.user_id).where(scope.c.user_id==uid,
        scope.c.entity_id==entity_id,scope.c.business_line_id==line_id)).first():
        fail("PERSON_SCOPE","归属人员未授权该会务主体",422)
    return person


def context(db,u,entity_id,write=False):
    from .router import find_line
    from app.modules.business_bridge.router import check_scope
    line=find_line(db,"exhibition")
    entity=db.get(Entity,entity_id)
    if not entity or not entity.is_active:
        fail("ENTITY_INVALID","经营主体无效",422)
    if write or not is_finance(u):
        check_scope(db,u,entity_id,line.id,write)
    return line.id


def people(db,u,entity_id):
    line_id=context(db,u,entity_id)
    persons=eligible_users(db,entity_id,line_id)
    me=db.get(User,u.id)
    if me and me.is_active and all(x.id!=me.id for x in persons):
        persons.append(me)
    return [{"id":x.id,"name":x.display_name,"can_receive":x.id==u.id or "owner" in u.roles}
        for x in persons if x.id==u.id or is_finance(u) or "ops_clerk" in u.roles]


def target_for_claim(db,u,p,line_id):
    # Serialize lazy creation per entity; no new project/ledger fact created.
    # Acquire entity lock only after invoice-family locks in the caller.
    db.execute(select(Entity.id).where(Entity.id==p.entity_id).with_for_update()).scalar_one()
    uid=p.person_user_id
    if p.kind=="team" and uid is not None:
        fail("TEAM_WITH_PERSON","团队费用不能指定个人归属",422)
    person=ensure_recipient(db,u,p.entity_id,line_id,uid) if p.kind=="personal" else None
    q=select(CostTarget).where(CostTarget.entity_id==p.entity_id,CostTarget.business_line_id==line_id,
        CostTarget.kind==p.kind,CostTarget.person_user_id==uid)
    old=db.execute(q).scalar_one_or_none()
    if old:return old
    code="EX-COST-TEAM" if p.kind=="team" else f"EX-COST-PERSON-{uid}"
    name="会务团队公共费用" if p.kind=="team" else "会务个人 · "+person.display_name
    if db.execute(select(targets.c.id).where(targets.c.entity_id==p.entity_id,targets.c.business_line_id==line_id,targets.c.code==code)).first():
        fail("COST_TARGET_CONFLICT","费用目标编号已存在，请人工核验")
    tid=db.execute(insert(targets).values(entity_id=p.entity_id,business_line_id=line_id,code=code,name=name,kind="expense",active=True).returning(targets.c.id)).scalar_one()
    target=CostTarget(target_id=tid,entity_id=p.entity_id,business_line_id=line_id,kind=p.kind,person_user_id=uid)
    db.add(target);db.flush()
    return target


def validate_metadata(db,u,p,line_id):
    if not p.purpose.strip() or not p.reason.strip():
        fail("PURPOSE_REQUIRED","请填写用途与领取原因",422)
    if p.payer_type=="employee":
        if not p.payer_user_id or p.reimbursement_intent not in {"pending","self_paid"}:
            fail("PAYER_INTENT","个人付款须指定付款人和是否报销",422)
        payer=db.get(User,p.payer_user_id)
        if not payer or not payer.is_active:
            fail("PAYER_INVALID","付款人无效",422)
        if payer.id!=u.id and not db.execute(select(scope.c.user_id).where(scope.c.user_id==payer.id,
            scope.c.entity_id==p.entity_id,scope.c.business_line_id==line_id)).first():
            fail("PAYER_SCOPE","付款人未授权该经营主体会务业务",422)
    elif p.payer_user_id is not None or p.reimbursement_intent!="none":
        fail("PAYER_INTENT","非个人付款不能设置个人报销",422)


def claim_cost(db,u,p):
    from app.modules.business_bridge.router import Claim, claim_batch_impl, lock_invoice_families
    line_id=context(db,u,p.entity_id,True)
    validate_metadata(db,u,p,line_id)
    invoice_ids=db.execute(select(alloc.c.invoice_id).where(alloc.c.id.in_(p.allocation_ids)).distinct()).scalars().all()
    lock_invoice_families(db,invoice_ids)
    target=target_for_claim(db,u,p,line_id)
    result=claim_batch_impl(Claim(entity_id=p.entity_id,business_line_id=line_id,target_id=target.target_id,
        allocation_ids=p.allocation_ids,reason=p.reason),db,u,cost_claim=True,commit=False)
    for entry in result["invoices"]:
        claim_id=entry["claim_id"]
        if entry["is_red"]:
            # Red invoices always inherit the blue claim's purpose/intent; never create an expense.
            continue
        db.add(CostClaim(claim_id=claim_id,purpose=p.purpose.strip(),payer_type=p.payer_type,
            payer_user_id=p.payer_user_id,reimbursement_intent=p.reimbursement_intent))
    db.flush()
    db.commit()
    return result


def cost_metadata(db, claim_id, inv, target_id):
    if not inv.is_red:
        return db.get(CostClaim,claim_id)
    if not inv.original_invoice_id:
        return None
    return db.execute(select(CostClaim).join(classify,classify.c.id==CostClaim.claim_id)
        .join(alloc,alloc.c.id==classify.c.allocation_id).where(alloc.c.invoice_id==inv.original_invoice_id,
        alloc.c.active.is_(True),classify.c.active.is_(True),classify.c.target_id==target_id)).scalar_one_or_none()


def archive(db,u,entity_id,kind,person_user_id,after_id,limit):
    line_id=context(db,u,entity_id)
    if kind=="personal":
        uid=person_user_id or u.id
        if uid!=u.id and not is_finance(u):
            fail("PERSONAL_COST_FORBIDDEN","无权查看他人个人发票",403)
    else:
        if person_user_id is not None:fail("TEAM_WITH_PERSON","团队归属不指定人员",422)
        uid=None
    q=select(classify.c.id.label("claim_id"),classify.c.allocation_id,classify.c.target_id,
        classify.c.net,classify.c.tax,classify.c.reason,Invoice).select_from(classify).join(
        alloc,alloc.c.id==classify.c.allocation_id).join(Invoice,Invoice.id==alloc.c.invoice_id).join(
        CostTarget,CostTarget.target_id==classify.c.target_id).where(
        CostTarget.entity_id==entity_id,CostTarget.business_line_id==line_id,CostTarget.kind==kind,
        CostTarget.person_user_id==uid,Invoice.entity_id==entity_id,alloc.c.business_line_id==line_id,
        alloc.c.active.is_(True),classify.c.active.is_(True),classify.c.id>after_id).order_by(classify.c.id).limit(limit)
    result=[]
    for row in db.execute(q):
        cid,aid,tid,net,tax,reason,inv=row
        meta=cost_metadata(db,cid,inv,tid)
        payer=db.get(User,meta.payer_user_id) if meta and meta.payer_user_id else None
        out={"claim_id":cid,"allocation_id":aid,"target_id":tid,"invoice_no":inv.invoice_no,
            "issue_date":inv.issue_date.isoformat(),"currency":inv.currency_code,"counterparty_name":inv.counterparty_name,
            "net":str(net),"tax":str(tax),"total":str(net+tax),"is_red":inv.is_red,"reason":reason,
            "purpose":meta.purpose if meta else None,"payer_type":meta.payer_type if meta else None,
            "payer_user_name":payer.display_name if payer else None,"reimbursement_intent":meta.reimbursement_intent if meta else None,
            "reimbursement_state":"not_requested"}
        if meta and meta.reimbursement_intent=="self_paid":
            out["reimbursement_state"]="self_paid"
        if meta and meta.reimbursement_intent=="pending" and not inv.is_red:
            from .finance_links import link_view
            # An employee user and a treasury employee Party are separate identities.
            # A bare invoice match is not proof that the same payer was reimbursed.
            bound=db.execute(select(PersonalAdvance,PersonalAdvanceItem).join(PersonalAdvanceItem,PersonalAdvanceItem.advance_id==PersonalAdvance.id)
                .where(PersonalAdvanceItem.invoice_id==inv.id,PersonalAdvanceItem.is_active_binding.is_(True))).first()
            if not bound:
                out["reimbursement_state"]="awaiting_submission"
            else:
                advance,item=bound
                if (advance.entity_id!=entity_id or advance.currency_code!=inv.currency_code or
                        item.business_line_id!=line_id or item.project_id is not None or item.amount>net+tax or
                        inv.tax_status=="void"):
                    out["reimbursement_state"]="invalid"
                else:
                    out["reimbursement_state"]="needs_payer_review"
                    out["advance_no"]=advance.advance_no
                    # Reuse the existing explicitly confirmed finance link, not a second settlement.
                    match=db.execute(select(ExhibitionFinanceLink,ExhibitionExpense)
                        .join(ExhibitionExpense,ExhibitionExpense.id==ExhibitionFinanceLink.expense_id)
                        .where(ExhibitionFinanceLink.advance_item_id==item.id,ExhibitionFinanceLink.released_at.is_(None),
                               ExhibitionExpense.entity_id==entity_id,ExhibitionExpense.business_line_id==line_id,
                               ExhibitionExpense.project_id.is_(None),ExhibitionExpense.payer_user_id==meta.payer_user_id)).first()
                    if match:
                        link,expense=match
                        verified=link_view(db,link,"expense",expense,None)
                        out["reimbursement_state"]=verified["state"]
                        out["reimbursement_amount"]=verified["amount"]
                        if verified["state"]=="reimbursed" and item.amount<net+tax:
                            out["reimbursement_state"]="partial_invoice"
        if inv.is_red:out["reimbursement_state"]="red_offset"
        result.append(out)
    return result
