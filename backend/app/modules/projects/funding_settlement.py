"""Cooperation cash settlement: business plans and immutable source references, never GL posting."""
from datetime import date, datetime, timezone
from decimal import Decimal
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
