from decimal import Decimal
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, insert, update, delete, and_, func, literal
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.errors import AppError
from app.modules.foundation.deps import CurrentUser, get_current_user, require_roles
from app.modules.foundation.models import BusinessLine, Entity, User
from app.modules.foundation.service import write_audit_log
from app.modules.ledger.models import AccountingPeriod
from app.modules.ledger.service import ensure_period_open
from app.modules.treasury.models import Invoice, InvoiceLine
from .models import scope, targets, alloc, classify, revisions
from .rules import validate_splits, state

router = APIRouter(prefix="/api/v1/business-bridge", tags=["business-bridge"])
FINANCE = ("owner","finance_approver","finance_clerk")
READ = (*FINANCE,"viewer")
CODES = {"coffee","exhibition","alsvid","shared"}

class SignedMoney(BaseModel):
    net: Decimal
    tax: Decimal

    @field_validator("net","tax",mode="before")
    @classmethod
    def strict_money(cls, v):
        from .rules import amount
        if isinstance(v,(float,bool)):
            raise ValueError("金额必须以十进制字符串传输")
        return amount(v)

class Split(SignedMoney):
    business_line_id: int

class InternalSplit(SignedMoney):
    target_id: int

class Assign(BaseModel):
    version: int = Field(ge=0)
    reason: str = Field(min_length=1,max_length=500)
    splits: list[Split] = Field(max_length=100)

class Classify(BaseModel):
    version: int = Field(ge=0)
    reason: str = Field(min_length=1,max_length=500)
    splits: list[InternalSplit] = Field(max_length=100)

class Target(BaseModel):
    entity_id: int
    business_line_id: int
    code: str = Field(min_length=1,max_length=64)
    name: str = Field(min_length=1,max_length=200)
    kind: str = Field(pattern="^(meeting|contract|procurement|sales|expense|other)$")

class Membership(BaseModel):
    user_id: int
    entity_id: int
    business_line_id: int
    can_classify: bool = False
    enabled: bool = True

def fail(code, message, status=409):
    raise AppError(code,message,status_code=status)

def rows(db, statement):
    return [dict(r) for r in db.execute(statement).mappings().all()]

def active_line(db, line_id):
    line=db.get(BusinessLine,line_id)
    if not line or not line.is_active or line.code not in CODES:
        fail("LINE_INVALID","业务线无效",422)
    return line

def check_scope(db,u,entity,line,write=False):
    active_line(db,line)
    if "owner" in u.roles:
        return
    membership=db.execute(select(scope).where(scope.c.user_id==u.id,scope.c.entity_id==entity,scope.c.business_line_id==line)).mappings().first()
    if not membership or (write and (not membership["can_classify"] or "ops_clerk" not in u.roles)):
        fail("FORBIDDEN","无该经营主体和业务线权限",403)

def invoice(db,id,lock=False):
    q=select(Invoice).where(Invoice.id==id)
    if lock:q=q.with_for_update()
    inv=db.execute(q).scalar_one_or_none()
    if not inv:fail("NOT_FOUND","发票不存在",404)
    return inv

def version(db,id):
    return db.execute(select(revisions.c.version).where(revisions.c.invoice_id==id)).scalar_one_or_none() or 0

def guard(db,inv,expected):
    if version(db,inv.id)!=expected:fail("STALE_VERSION","数据已经更新，请刷新后重试")
    if inv.tax_status=="void":fail("VOID","作废发票不能归属")
    # Lock the period row before changing classification, and respect the original ledger guard.
    db.execute(select(AccountingPeriod).where(AccountingPeriod.entity_id==inv.entity_id,AccountingPeriod.period_ym==inv.period_ym).with_for_update()).scalar_one_or_none()
    ensure_period_open(db,inv.entity_id,inv.issue_date)
    if inv.journal_entry_id is not None:
        fail("POSTED","已生成凭证的发票须走财务调整流程，不在这里改归属")

def bump(db,id,v):
    if v==0: db.execute(insert(revisions).values(invoice_id=id,version=1))
    else:db.execute(update(revisions).where(revisions.c.invoice_id==id).values(version=v+1))

def audit(db,u,action,id,before,after):
    write_audit_log(db,actor_user_id=u.id,actor_username=u.username,action=action,
        resource_type="business_bridge",resource_id=id,before_snapshot=before,after_snapshot=after,ip_address=u.ip_address)

def allocations(db,id):
    return rows(db,select(alloc).where(alloc.c.invoice_id==id,alloc.c.active.is_(True)).order_by(alloc.c.id))

def classifications(db,id):
    return rows(db,select(classify).where(classify.c.allocation_id==id,classify.c.active.is_(True)).order_by(classify.c.id))

def money_dict(r):
    return {k:(str(v) if isinstance(v,Decimal) else v) for k,v in r.items()}

def allocation_view(db,a):
    children=classifications(db,a["id"])
    line=db.get(BusinessLine,a["business_line_id"])
    status="assigned" if line.code=="shared" else state(a["net"],a["tax"],children)
    claimed=[]
    for child in children:
        t=db.execute(select(targets.c.id,targets.c.code,targets.c.name,targets.c.kind).where(targets.c.id==child["target_id"])).mappings().first()
        claimed.append({"target_id":child["target_id"],"code":t["code"] if t else None,
            "name":t["name"] if t else None,"kind":t["kind"] if t else None,
            "net":str(child["net"]),"tax":str(child["tax"])})
    return {**money_dict(a),"classification_status":status,"classifications":[money_dict(x) for x in children],
        "claim_status":"claimed" if children else "unclaimed","claim_targets":claimed}

def finance_view(db,inv):
    a=allocations(db,inv.id)
    remaining=validate_splits(inv.amount_excl_tax,inv.tax_amount,a)
    status=state(inv.amount_excl_tax,inv.tax_amount,a)
    item_names=db.execute(select(InvoiceLine.item_name).where(InvoiceLine.invoice_id==inv.id).order_by(InvoiceLine.line_no)).scalars().all()
    item_summary="；".join([x for x in item_names if x]) or inv.remark or "—"
    return {"id":inv.id,"entity_id":inv.entity_id,"invoice_no":inv.invoice_no,"direction":inv.direction,
        "issue_date":inv.issue_date,"counterparty_name":inv.counterparty_name,"currency":inv.currency_code,
        "item_summary":item_summary,
        "net":str(inv.amount_excl_tax),"tax":str(inv.tax_amount),"total":str(inv.total_amount),
        "remaining_net":str(remaining[0]),"remaining_tax":str(remaining[1]),"version":version(db,inv.id),
        "assignment_status":status,"legacy_business_line_id":inv.business_line_id,
        "allocations":[allocation_view(db,x) for x in a]}

@router.get("/finance/invoices")
def finance_list(direction:str=Query(pattern="^(input|output)$"),entity_id:int|None=None,
        assignment:str=Query("all",pattern="^(all|unassigned|partial|assigned)$"), after_id:int=0,limit:int=Query(100,ge=1,le=200),db:Session=Depends(get_db),u:CurrentUser=Depends(require_roles(*READ))):
    q=select(Invoice).where(Invoice.direction==direction,Invoice.id>after_id)
    if entity_id is not None:q=q.where(Invoice.entity_id==entity_id)
    active=select(alloc.c.id).where(alloc.c.invoice_id==Invoice.id,alloc.c.active.is_(True)).exists()
    sums=lambda col: select(func.coalesce(func.sum(col),0)).where(alloc.c.invoice_id==Invoice.id,alloc.c.active.is_(True)).scalar_subquery()
    complete=and_(sums(alloc.c.net)==Invoice.amount_excl_tax,sums(alloc.c.tax)==Invoice.tax_amount)
    if assignment=="unassigned":q=q.where(~active)
    elif assignment=="partial":q=q.where(active,~complete)
    elif assignment=="assigned":q=q.where(active,complete)
    return [finance_view(db,i) for i in db.execute(q.order_by(Invoice.id).limit(limit)).scalars()]

@router.get("/finance/invoices/{invoice_id}")
def finance_detail(invoice_id:int,db:Session=Depends(get_db),u:CurrentUser=Depends(require_roles(*READ))):
    return finance_view(db,invoice(db,invoice_id))

@router.put("/finance/invoices/{invoice_id}/allocations")
def assign(invoice_id:int,p:Assign,db:Session=Depends(get_db),u:CurrentUser=Depends(require_roles(*FINANCE))):
    inv=invoice(db,invoice_id,True)
    guard(db,inv,p.version)
    if not p.reason.strip():fail("REASON","请填写变更原因",422)
    data=[x.model_dump() for x in p.splits]
    if len({x.business_line_id for x in p.splits})!=len(p.splits):fail("DUPLICATE","每个业务线只能有一条分配",422)
    validate_splits(inv.amount_excl_tax,inv.tax_amount,data)
    for x in p.splits:active_line(db,x.business_line_id)
    old=allocations(db,inv.id)
    # Do not erase a project's work silently. Finance must first ask that project to revoke its own classifications.
    if any(classifications(db,a["id"]) for a in old):fail("CLASSIFIED","已有项目分类，请先由项目撤回内部分类")
    db.execute(update(alloc).where(alloc.c.invoice_id==inv.id,alloc.c.active.is_(True)).values(active=False))
    for x in data:db.execute(insert(alloc).values(invoice_id=inv.id,**x,reason=p.reason,created_by=u.id))
    bump(db,inv.id,p.version)
    audit(db,u,"invoice.allocate",inv.id,{"allocations":old},{"allocations":data,"reason":p.reason})
    result=finance_view(db,inv)
    db.commit()
    return result

@router.get("/project/inbox")
def inbox(entity_id:int,business_line_id:int,claim:str=Query("all",pattern="^(all|claimed|unclaimed)$"),
        after_id:int=0,limit:int=Query(100,ge=1,le=200),db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    check_scope(db,u,entity_id,business_line_id)
    q=select(alloc).join(Invoice,Invoice.id==alloc.c.invoice_id).where(Invoice.entity_id==entity_id,
      alloc.c.business_line_id==business_line_id,alloc.c.active.is_(True),alloc.c.id>after_id)
    taken=select(classify.c.id).where(classify.c.allocation_id==alloc.c.id,classify.c.active.is_(True)).exists()
    if claim=="claimed": q=q.where(taken)
    elif claim=="unclaimed": q=q.where(~taken)
    result=[]
    for a in rows(db,q.order_by(alloc.c.id).limit(limit)):
        i=invoice(db,a["invoice_id"])
        # No full invoice amount, other projects, or whole-file download link.
        result.append({**allocation_view(db,a),"invoice_no":i.invoice_no,"direction":i.direction,
            "issue_date":i.issue_date,"counterparty_name":i.counterparty_name,"currency":i.currency_code,"version":version(db,i.id)})
    return result

@router.get("/project/targets")
def list_targets(entity_id:int,business_line_id:int,db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    check_scope(db,u,entity_id,business_line_id)
    result=rows(db,select(targets).where(targets.c.entity_id==entity_id,targets.c.business_line_id==business_line_id,targets.c.active.is_(True)).order_by(targets.c.code))
    # Meeting archive totals come from claimed allocations only; no ledger side effects.
    for t in result:
        agg=db.execute(select(func.count(classify.c.id),func.coalesce(func.sum(classify.c.net),0),func.coalesce(func.sum(classify.c.tax),0))
            .where(classify.c.target_id==t["id"],classify.c.active.is_(True))).one()
        t["claimed_count"]=int(agg[0]); t["claimed_net"]=str(agg[1]); t["claimed_tax"]=str(agg[2])
    return result

@router.post("/project/targets",status_code=201)
def create_target(p:Target,db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    check_scope(db,u,p.entity_id,p.business_line_id,True)
    if not db.get(Entity,p.entity_id):fail("ENTITY","主体不存在",404)
    data=p.model_dump()
    data["code"]=p.code.strip(); data["name"]=p.name.strip()
    if not data["code"] or not data["name"]:fail("TARGET","编号和名称不能为空",422)
    if db.execute(select(targets.c.id).where(targets.c.entity_id==p.entity_id,targets.c.business_line_id==p.business_line_id,targets.c.code==data["code"])).first():fail("DUPLICATE","编号已存在")
    from sqlalchemy.exc import IntegrityError
    try:
        r=dict(db.execute(insert(targets).values(**data).returning(*targets.c)).mappings().one())
        audit(db,u,"target.create",r["id"],None,data);db.commit()
    except IntegrityError:
        db.rollback();fail("DUPLICATE","编号已存在或主体无效")
    return r

@router.put("/project/allocations/{allocation_id}/classifications")
def classify_invoice(allocation_id:int,p:Classify,db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    a=db.execute(select(alloc).where(alloc.c.id==allocation_id)).mappings().first()
    if not a:fail("NOT_FOUND","分配不存在",404)
    inv=invoice(db,a["invoice_id"],True)
    check_scope(db,u,inv.entity_id,a["business_line_id"],True)
    guard(db,inv,p.version)
    a=db.execute(select(alloc).where(alloc.c.id==allocation_id,alloc.c.active.is_(True))).mappings().first()
    if not a:fail("REVOKED","分配已撤回")
    if active_line(db,a["business_line_id"]).code=="shared":fail("SHARED","公司公共不需要内部归类")
    if not p.reason.strip():fail("REASON","请填写变更原因",422)
    data=[x.model_dump() for x in p.splits]
    validate_splits(a["net"],a["tax"],data)
    if len({x.target_id for x in p.splits})!=len(p.splits):fail("DUPLICATE","归类目标重复",422)
    for x in p.splits:
        t=db.execute(select(targets).where(targets.c.id==x.target_id,targets.c.entity_id==inv.entity_id,targets.c.business_line_id==a["business_line_id"],targets.c.active.is_(True))).first()
        if not t:fail("TARGET_SCOPE","归类目标不属于该项目或主体",422)
    old=classifications(db,allocation_id)
    db.execute(update(classify).where(classify.c.allocation_id==allocation_id,classify.c.active.is_(True)).values(active=False))
    for x in data:db.execute(insert(classify).values(allocation_id=allocation_id,**x,reason=p.reason,created_by=u.id))
    bump(db,inv.id,p.version)
    audit(db,u,"invoice.classify",allocation_id,{"classifications":old},{"classifications":data,"reason":p.reason})
    result=allocation_view(db,dict(a));result["version"]=p.version+1
    db.commit()
    return result

class Claim(BaseModel):
    entity_id: int
    business_line_id: int
    target_id: int
    allocation_ids: list[int] = Field(min_length=1,max_length=200)
    reason: str = Field(min_length=1,max_length=500)


@router.post("/project/claims")
def claim_batch(p:Claim,db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    """Project claims N pool invoices into one meeting in a single transaction.

    A claimed invoice can never be claimed again by another meeting: rule 4 of the
    design (one invoice, one archive). Re-claiming to the same meeting is a no-op.
    """
    check_scope(db,u,p.entity_id,p.business_line_id,True)
    tgt=db.execute(select(targets).where(targets.c.id==p.target_id,targets.c.entity_id==p.entity_id,
        targets.c.business_line_id==p.business_line_id,targets.c.active.is_(True))).mappings().first()
    if not tgt: fail("TARGET_SCOPE","领取目标不属于该项目或主体",422)
    line=active_line(db,p.business_line_id)
    if line.code=="shared": fail("SHARED","公司公共不需要项目领取",422)
    if not p.reason.strip(): fail("REASON","请填写领取原因",422)

    ids=list(dict.fromkeys(p.allocation_ids))
    # Lock the pool rows first so two projects cannot claim the same invoice concurrently.
    locked=rows(db,select(alloc).where(alloc.c.id.in_(ids),alloc.c.active.is_(True)).with_for_update())
    found={a["id"] for a in locked}
    missing=[i for i in ids if i not in found]
    if missing: fail("ALLOC_NOT_FOUND","以下分配不存在或已撤回："+",".join(map(str,missing)),404)

    claimed=[]; skipped=0; posted=[]
    for a in locked:
        inv=invoice(db,a["invoice_id"],True)
        if inv.entity_id!=p.entity_id or a["business_line_id"]!=p.business_line_id:
            fail("SCOPE_MISMATCH","发票 "+inv.invoice_no+" 不属于该主体和业务线",409)
        existing=classifications(db,a["id"])
        if existing:
            if all(x["target_id"]==p.target_id for x in existing):
                skipped+=1; continue
            others=db.execute(select(targets.c.code).where(targets.c.id.in_([x["target_id"] for x in existing]))).scalars().all()
            fail("ALREADY_CLAIMED","发票 "+inv.invoice_no+" 已被 "+"/".join([x for x in others if x] or ["其它会议"])+" 领取，不能重复领取",409)
        guard(db,inv,version(db,inv.id))
        if not (a["net"] or 0) and not (a["tax"] or 0):
            fail("ZERO","发票 "+inv.invoice_no+" 分配金额为零，无法领取",422)
        db.execute(insert(classify).values(allocation_id=a["id"],target_id=p.target_id,
            net=a["net"],tax=a["tax"],reason=p.reason,created_by=u.id))
        bumped=version(db,inv.id); bump(db,inv.id,bumped)
        audit(db,u,"invoice.claim",inv.id,{"target_id":None},
            {"target_id":p.target_id,"target_code":tgt["code"],"allocation_id":a["id"],
             "net":str(a["net"]),"tax":str(a["tax"]),"reason":p.reason})
        claimed.append({"invoice_no":inv.invoice_no,"allocation_id":a["id"],"net":str(a["net"]),"tax":str(a["tax"])})
    db.commit()
    return {"target":{"id":tgt["id"],"code":tgt["code"],"name":tgt["name"]},"claimed":len(claimed),
        "skipped":skipped,"invoices":claimed,
        "claimed_net":str(sum((Decimal(x["net"]) for x in claimed),Decimal("0"))),
        "claimed_tax":str(sum((Decimal(x["tax"]) for x in claimed),Decimal("0")))}


@router.get("/project/archive")
def project_archive(entity_id:int,business_line_id:int,target_id:int,db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    """Meeting financial archive: only claimed amounts, never the whole invoice."""
    check_scope(db,u,entity_id,business_line_id)
    tgt=db.execute(select(targets).where(targets.c.id==target_id,targets.c.entity_id==entity_id,
        targets.c.business_line_id==business_line_id)).mappings().first()
    if not tgt: fail("NOT_FOUND","会议不存在",404)
    q=select(classify).where(classify.c.target_id==target_id,classify.c.active.is_(True)).order_by(classify.c.id)
    items=[]
    for c in rows(db,q):
        a=db.execute(select(alloc).where(alloc.c.id==c["allocation_id"])).mappings().first()
        if not a or not a["active"]: continue
        inv=invoice(db,a["invoice_id"])
        items.append({"allocation_id":a["id"],"invoice_id":inv.id,"invoice_no":inv.invoice_no,
            "direction":inv.direction,"issue_date":inv.issue_date,"counterparty_name":inv.counterparty_name,
            "currency":inv.currency_code,"net":str(c["net"]),"tax":str(c["tax"]),
            "claimed_at":c["created_at"].isoformat() if c["created_at"] else None,"reason":c["reason"]})
    return {"target":dict(tgt),"items":items,"count":len(items),
        "total_net":str(sum((Decimal(x["net"]) for x in items),Decimal("0"))),
        "total_tax":str(sum((Decimal(x["tax"]) for x in items),Decimal("0")))}


@router.get("/admin/memberships")
def memberships(db:Session=Depends(get_db),u:CurrentUser=Depends(require_roles("owner"))):
    return rows(db,select(scope).order_by(scope.c.user_id,scope.c.entity_id,scope.c.business_line_id))

@router.put("/admin/memberships")
def set_membership(p:Membership,db:Session=Depends(get_db),u:CurrentUser=Depends(require_roles("owner"))):
    active_line(db,p.business_line_id)
    user=db.get(User,p.user_id);entity=db.get(Entity,p.entity_id)
    if not user or not user.is_active or not entity or not entity.is_active:fail("MEMBER","用户或主体无效",422)
    condition=and_(scope.c.user_id==p.user_id,scope.c.entity_id==p.entity_id,scope.c.business_line_id==p.business_line_id)
    old=db.execute(select(scope).where(condition)).mappings().first()
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    data=p.model_dump(exclude={"enabled"})
    if p.enabled:
        db.execute(pg_insert(scope).values(**data).on_conflict_do_update(index_elements=[scope.c.user_id,scope.c.entity_id,scope.c.business_line_id],set_={"can_classify":p.can_classify}))
    else:db.execute(delete(scope).where(condition))
    audit(db,u,"scope.change",p.user_id,dict(old) if old else None,p.model_dump())
    db.commit()
    return {"ok":True}

@router.get("/project/scopes")
def my_scopes(db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    q=select(Entity.id.label("entity_id"),Entity.name.label("entity_name"),BusinessLine.id.label("business_line_id"),BusinessLine.code.label("business_line_code"),BusinessLine.name.label("business_line_name"))
    if "owner" in u.roles:
        from sqlalchemy import true
        q=q.select_from(Entity).join(BusinessLine,true()).add_columns(literal(True).label("can_classify"))
    else:
        q=q.select_from(scope).join(Entity,Entity.id==scope.c.entity_id).join(BusinessLine,BusinessLine.id==scope.c.business_line_id).where(scope.c.user_id==u.id).add_columns(scope.c.can_classify)
    return rows(db,q.where(Entity.is_active.is_(True),BusinessLine.is_active.is_(True),BusinessLine.code.in_(CODES)))

@router.get("/capabilities")
def capabilities(u:CurrentUser=Depends(get_current_user)):
    from dataclasses import asdict
    from .module_contracts import MODULES
    return [asdict(m) for m in MODULES]
