"""Reconcile exhibition business records against authoritative treasury/ledger facts.

No journal, bank transaction, original document, or reimbursement is written here.
"""
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, select, or_

from app.core.errors import AppError
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import Party
from app.modules.ledger.models import Account, AccountingPeriod, JournalEntry, SubledgerItem, SubledgerSettlement
from app.modules.ledger.service import ensure_period_open
from app.modules.treasury.models import BankAccount, BankTransaction, BankTxAllocation, Invoice, PersonalAdvance, PersonalAdvanceItem
from app.modules.business_bridge.models import alloc, classify
from .models import (ExhibitionFinanceLink as Link, ExhibitionFunding, ExhibitionPayment,
                     ExhibitionExpense, ExhibitionProject, ExhibitionTargetLink, ExhibitionFundingPayout, ExhibitionExpensePaymentRef)
from .models import ExhibitionExpensePayerSplit

Kind = Literal["funding", "payment", "expense", "payout"]
TARGETS = {"funding": ExhibitionFunding, "payment": ExhibitionPayment, "expense": ExhibitionExpense, "payout": ExhibitionFundingPayout}
ZERO = Decimal("0")
FINANCE = {"owner", "finance_clerk", "finance_approver"}


class LinkIn(BaseModel):
    kind: Kind
    target_id: int = Field(gt=0)
    source_id: int = Field(gt=0)
    split_id: int | None = Field(default=None,gt=0)
    reason: str = Field(min_length=1, max_length=500)


class ReleaseIn(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


def fail(code, message, status=409):
    raise AppError(code, message, status_code=status)


def require_finance(u: CurrentUser):
    if not u.roles & FINANCE:
        fail("FORBIDDEN", "仅财务授权人员可核对真实资金及报销", 403)


def target_column(kind):
    return getattr(Link, kind + "_id")


def target_record(db, kind, target_id, lock=False):
    q = select(TARGETS[kind]).where(TARGETS[kind].id == target_id)
    if lock:
        q = q.with_for_update()
    target = db.execute(q).scalar_one_or_none()
    if not target:
        fail("TARGET_NOT_FOUND", "会务业务记录不存在", 404)
    project = db.execute(select(ExhibitionProject).where(ExhibitionProject.id==target.project_id)
        .with_for_update()).scalar_one_or_none() if lock and target.project_id else (
        db.get(ExhibitionProject,target.project_id) if target.project_id else None)
    if kind != "expense" and not project:
        fail("PROJECT_NOT_FOUND", "会务项目不存在", 404)
    return target, project


def scope_values(target, project):
    if project:
        return project.entity_id, project.business_line_id, project.id, project.budget_currency
    # Team expense has no meeting; existing team expense records are CNY business facts.
    return target.entity_id, target.business_line_id, None, "CNY"


def guard_project(project):
    if project and project.status in {"settled", "archived", "cancelled"}:
        fail("PROJECT_CLOSED", "已结清、归档或取消的项目不能修改财务关联")


def guard_period(db, entity_id, date):
    db.execute(select(AccountingPeriod).where(AccountingPeriod.entity_id == entity_id,
        AccountingPeriod.period_ym == date.strftime("%Y-%m")).with_for_update()).scalar_one_or_none()
    ensure_period_open(db, entity_id, date)


def active_links(db, kind, target_id):
    return db.execute(select(Link).where(target_column(kind)==target_id,
        Link.released_at.is_(None)).order_by(Link.id)).scalars().all()


def expense_payment_ids(db, expense):
    ids=set(db.execute(select(ExhibitionExpensePaymentRef.payment_id).where(
        ExhibitionExpensePaymentRef.expense_id==expense.id)).scalars())
    if expense.payment_id is not None:ids.add(expense.payment_id)
    return sorted(ids)


def payment_used(db,payment_id,exclude_expense_id=None):
    q=select(ExhibitionExpensePaymentRef.expense_id).where(ExhibitionExpensePaymentRef.payment_id==payment_id)
    legacy=select(ExhibitionExpense.id).where(ExhibitionExpense.payment_id==payment_id)
    if exclude_expense_id is not None:
        q=q.where(ExhibitionExpensePaymentRef.expense_id!=exclude_expense_id)
        legacy=legacy.where(ExhibitionExpense.id!=exclude_expense_id)
    return bool(db.execute(q.limit(1)).first() or db.execute(legacy.limit(1)).first())


def _bank_tx_amount(db, tx_id):
    tx = db.get(BankTransaction, tx_id) if tx_id is not None else None
    return tx.amount if tx is not None else ZERO


def _payment_amount(db, payment_id):
    payment = db.get(ExhibitionPayment, payment_id) if payment_id is not None else None
    return payment.amount if payment is not None else ZERO


def reserved_expense(db,expense,payment_ids=None):
    """Include invalid-but-active references until an explicit finance correction."""
    directly=sum((_bank_tx_amount(db,x.bank_tx_id) for x in active_links(db,"expense",expense.id)
                  if x.bank_tx_id is not None),ZERO)
    ids=expense_payment_ids(db,expense) if payment_ids is None else payment_ids
    return directly+sum((_payment_amount(db,i) for i in ids),ZERO)


def split_record(db, split_id, expense_id=None, lock=False):
    q=select(ExhibitionExpensePayerSplit).where(ExhibitionExpensePayerSplit.id==split_id)
    if expense_id is not None:q=q.where(ExhibitionExpensePayerSplit.expense_id==expense_id)
    if lock:q=q.with_for_update()
    split=db.execute(q).scalar_one_or_none()
    if not split:fail("PAYER_SPLIT_NOT_FOUND","费用付款分摊不存在",404)
    return split


def split_proxy(expense,split):
    return SimpleNamespace(expense_split_id=split.id, **{**{c:getattr(expense,c) for c in ("id","project_id","entity_id","business_line_id","contract_id")},
        "amount":split.amount,"payer_type":split.payer_type,"payer_user_id":split.payer_user_id,
        "reimbursement_status":"self_paid" if split.reimbursement_intent=="self_paid" else "pending"})


def split_reserved(db,split):
    return sum((_bank_tx_amount(db,x.bank_tx_id) for x in db.execute(select(Link).where(
        Link.expense_split_id==split.id,Link.released_at.is_(None),Link.bank_tx_id.is_not(None))).scalars()),ZERO)


def expense_payment_views(db,expense,project):
    views=[]
    for i in expense_payment_ids(db,expense):
        p=db.get(ExhibitionPayment,i)
        links=active_links(db,"payment",i)
        if (p and project and p.project_id==project.id and p.direction=="out" and
                p.amount>ZERO and p.amount<=expense.amount and p.contract_id==expense.contract_id and
                expense.payer_type!="employee" and links):
            v=link_view(db,links[0],"payment",p,project)
        else:
            v={"id":-i,"source_id":i,"state":"invalid","reference":"项目付款 #"+str(i),
               "amount":str(p.amount) if p else "0","accounts":[]}
        views.append({**v,"inherited_payment":True,"payment_id":i})
    return views


def assert_editable(db, kind, target_id, deletion=False):
    # History remains referentially intact, including released links.
    q = select(Link.id).where(target_column(kind)==target_id)
    if not deletion:
        q = q.where(Link.released_at.is_(None))
    if db.execute(q.limit(1)).first():
        fail("FINANCE_LINK_EXISTS", "已有财务关联，请先按财务更正流程处理；关联历史不可删除")


def posted(db, journal_id):
    journal = db.get(JournalEntry, journal_id) if journal_id else None
    return bool(journal and journal.status == "posted" and journal.entry_type != "reversal")


def bank_check(db, kind, target, project, tx):
    entity, line, pid, currency = scope_values(target, project)
    if (tx.entity_id, tx.business_line_id, tx.currency_code) != (entity, line, currency) or tx.project_id not in (None, pid):
        fail("FINANCE_SCOPE_MISMATCH", "银行流水主体、业务线、项目或币种不一致")
    if tx.claim_status not in {"claimed_direct", "claimed_subledger"} or not posted(db, tx.journal_entry_id):
        fail("BANK_NOT_POSTED", "银行流水须经财务认领、审核并有效过账")
    if kind == "payout":
        funding=db.get(ExhibitionFunding,target.funding_id)
        if (target.cancelled_at or not funding or funding.project_id!=project.id or not funding.investor_party_id
                or tx.direction!="out" or tx.accounting_mode!="direct" or tx.amount!=target.amount):
            fail("PAYOUT_BANK_MISMATCH","仅可匹配等额、同项目、明确合作人、已过账的直接科目支出流水")
    if kind == "funding" and (tx.direction != "in" or tx.accounting_mode != "direct"):
        fail("FUNDING_BANK_INVALID", "项目投入仅可关联已过账的直接科目收款")
    if kind == "payment" and (tx.direction != target.direction or tx.amount != target.amount or target.payer_type == "employee"):
        fail("PAYMENT_BANK_MISMATCH", "银行流水方向、金额或付款人不符；个人垫付请走报销")
    if kind == "expense" and (target.payer_type == "employee" or tx.direction != "out" or not ZERO < tx.amount <= target.amount):
        fail("EXPENSE_BANK_MISMATCH", "仅非个人垫付支出可整笔匹配正数、不超过支出金额的付款流水")
    accounts = []
    if tx.accounting_mode == "direct":
        rows = db.execute(select(BankTxAllocation, Account)
            .join(Account, Account.id == BankTxAllocation.account_id)
            .where(BankTxAllocation.bank_tx_id==tx.id)).all()
        if not rows or sum((a.amount for a,_ in rows), ZERO) != tx.amount:
            fail("BANK_ALLOCATION_INVALID", "银行科目分摊不完整")
        for a, account in rows:
            if a.business_line_id != line or a.project_id not in (None, pid) or a.journal_entry_id != tx.journal_entry_id:
                fail("BANK_ALLOCATION_SCOPE", "银行分摊行含其他业务或项目，不支持整笔关联")
            if kind == "payout" and (account.category not in {"liability","equity"} or
                    a.party_id!=funding.investor_party_id or a.project_id!=pid):
                fail("PAYOUT_ACCOUNT_OR_PARTY","合作款退回/分配须核对实际负债或权益科目、同一合作人及项目，不作为经营费用")
            if kind == "funding" and account.category not in {"liability", "equity"}:
                fail("FUNDING_ACCOUNT_INVALID", "投入款须由财务选择符合实际性质的负债或权益科目，禁止计入经营收入")
            if kind == "funding" and target.investor_party_id is not None and a.party_id != target.investor_party_id:
                fail("FUNDING_PARTY_MISMATCH", "流水往来单位与出资人不一致")
            accounts.append({"code":account.code, "name":account.name})
    elif tx.accounting_mode == "subledger":
        sl = db.get(SubledgerItem, tx.claimed_subledger_item_id) if tx.claimed_subledger_item_id else None
        if not sl or sl.entity_id != entity or sl.item_type == "employee_ap" or sl.business_line_id not in (None, line) or sl.status=="cancelled":
            fail("SUBLEDGER_SCOPE", "往来子账不符或属于员工报销，不可重复匹配项目付款")
        account = db.get(Account, sl.account_id)
        if account:
            accounts.append({"code":account.code,"name":account.name})
    else:
        fail("BANK_MODE_INVALID", "内部转账或挂账不能作为项目真实收入/支出")
    return accounts


def advance_check(db, target, project, item, advance):
    entity, line, pid, currency = scope_values(target, project)
    if target.payer_type != "employee" or target.reimbursement_status not in {"pending", "reimbursed"} or not target.payer_user_id:
        fail("EXPENSE_NOT_REIMBURSABLE", "仅可关联需报销的个人垫付费用")
    if (advance.entity_id, item.business_line_id, item.project_id, advance.currency_code) != (entity,line,pid,currency):
        fail("ADVANCE_SCOPE_MISMATCH", "报销的主体、业务线、项目或币种不一致")
    if not item.is_active_binding or advance.status not in {"pending_approval","posted","settled"} or item.amount != target.amount:
        fail("ADVANCE_AMOUNT_OR_STATUS", "报销明细金额不符或并非有效报销")
    inv = db.get(Invoice,item.invoice_id)
    if not inv or inv.entity_id != entity or inv.direction!="input" or inv.is_red or inv.tax_status=="void" or inv.currency_code!=currency:
        fail("ADVANCE_INVOICE_INVALID", "报销原始取得发票无效")
    # The actual invoice allocation must match the line; meeting costs require a claim to this meeting.
    aq = select(alloc.c.id).where(alloc.c.invoice_id==inv.id,alloc.c.active.is_(True),
         alloc.c.business_line_id==line,alloc.c.net+alloc.c.tax>=item.amount)
    from .models import ExhibitionInvoiceLink
    linked_claim=select(ExhibitionInvoiceLink.claim_id).where(ExhibitionInvoiceLink.expense_id==target.id)
    if db.execute(linked_claim.limit(1)).first():
        aq=aq.where(select(classify.c.id).where(classify.c.id.in_(linked_claim),
            classify.c.active.is_(True),classify.c.allocation_id==alloc.c.id).correlate(alloc).exists())
    if pid:
        aq = aq.join(classify,classify.c.allocation_id==alloc.c.id).join(
            ExhibitionTargetLink,ExhibitionTargetLink.target_id==classify.c.target_id).where(
            classify.c.active.is_(True),ExhibitionTargetLink.project_id==pid,
            classify.c.net+classify.c.tax>=item.amount)
    else:
        from .models import ExhibitionCostTarget, ExhibitionCostClaim
        eligible_cost=select(classify.c.id).join(ExhibitionCostTarget,ExhibitionCostTarget.target_id==classify.c.target_id).join(
            ExhibitionCostClaim,ExhibitionCostClaim.claim_id==classify.c.id).where(
            classify.c.allocation_id==alloc.c.id,classify.c.active.is_(True),
            ExhibitionCostTarget.entity_id==entity,ExhibitionCostTarget.business_line_id==line,
            ExhibitionCostClaim.payer_user_id==target.payer_user_id,
            ExhibitionCostClaim.reimbursement_intent=="pending",
            classify.c.net+classify.c.tax>=item.amount).exists()
        legacy_unclaimed=~select(classify.c.id).where(classify.c.allocation_id==alloc.c.id,classify.c.active.is_(True)).exists()
        aq = aq.where(or_(eligible_cost,legacy_unclaimed))
    if not db.execute(aq.limit(1)).first():
        fail("ADVANCE_INVOICE_SCOPE", "发票未分配或未领取至对应会务项目")
    party = db.get(Party,advance.employee_party_id)
    if not party or not party.is_active or party.entity_id not in (None,entity) or "employee" not in party.party_roles:
        fail("ADVANCE_EMPLOYEE_INVALID", "报销往来单位不是本主体有效员工")
    if party.employee_user_id != target.payer_user_id or item.expense_split_id != getattr(target, "expense_split_id", None):
        fail("ADVANCE_PAYER_MISMATCH", "报销人与实际垫付人或付款份额不符")
    return inv, party


def reimbursement_state(db, advance):
    if advance.status == "pending_approval":
        return "pending_approval"
    if advance.status not in {"posted","settled"} or not posted(db,advance.journal_entry_id):
        return "invalid"
    sl = db.get(SubledgerItem,advance.employee_subledger_item_id) if advance.employee_subledger_item_id else None
    if not sl or sl.item_type!="employee_ap" or sl.entity_id!=advance.entity_id or sl.party_id!=advance.employee_party_id or sl.status=="cancelled":
        return "invalid"
    # Only effective posted settlement entries count; partial settlement is at advance level,
    # so never assign the partially paid amount to a particular detail by guess.
    settled = db.execute(select(func.coalesce(func.sum(SubledgerSettlement.settled_orig_amount),0))
        .join(JournalEntry,JournalEntry.id==SubledgerSettlement.journal_entry_id)
        .where(SubledgerSettlement.subledger_item_id==sl.id,JournalEntry.status=="posted",
            JournalEntry.entry_type!="reversal")).scalar_one()
    if settled >= sl.orig_amount and sl.orig_amount==advance.total_amount:
        return "reimbursed"
    return "partial_settlement" if settled>0 else "awaiting_payment"


def link_view(db, link, kind, target, project):
    split=db.get(ExhibitionExpensePayerSplit,link.expense_split_id) if link.expense_split_id else None
    finance_target=split_proxy(target,split) if split and kind=="expense" else target
    out={"id":link.id,"reason":link.reason,"source_id":link.bank_tx_id or link.advance_item_id,
         "state":"invalid","amount":"0","accounts":[],"split_id":link.expense_split_id}
    try:
        if link.bank_tx_id is not None:
            tx=db.get(BankTransaction,link.bank_tx_id)
            if tx is not None:
                bank_acct=db.get(BankAccount,tx.bank_account_id) if tx.bank_account_id else None
                je=db.get(JournalEntry,tx.journal_entry_id) if tx.journal_entry_id else None
                out.update(
                    bank_tx_id=tx.id,
                    reference=tx.source_key,
                    amount=str(tx.amount),
                    currency=tx.currency_code,
                    date=tx.tx_date.isoformat(),
                    counterparty=tx.counterparty_raw,
                    bank_account_name=bank_acct.account_name if bank_acct else None,
                    journal_entry_id=je.id if je else tx.journal_entry_id,
                    journal_entry_no=je.entry_no if je else None,
                    journal_period_ym=je.period_ym if je else tx.period_ym,
                )
            accounts=bank_check(db,kind,finance_target,project,tx)
            out.update(accounts=accounts,state="verified")
        else:
            item=db.get(PersonalAdvanceItem,link.advance_item_id)
            adv=db.get(PersonalAdvance,item.advance_id)
            out.update(reference=adv.advance_no,amount=str(item.amount),currency=adv.currency_code,date=adv.claim_date.isoformat())
            inv,party=advance_check(db,finance_target,project,item,adv)
            out.update(invoice_no=inv.invoice_no,employee_name=party.name,state=reimbursement_state(db,adv))
            # A batch/partial reimbursement can involve multiple invoices. Only a
            # one-item reimbursement paid by a single exact bank settlement is a 1:1 bank reference.
            bank_rows=db.execute(select(BankTransaction).join(SubledgerSettlement,
                SubledgerSettlement.id==BankTransaction.subledger_settlement_id).where(
                SubledgerSettlement.subledger_item_id==adv.employee_subledger_item_id,
                BankTransaction.entity_id==adv.entity_id,BankTransaction.direction=="out",
                BankTransaction.currency_code==adv.currency_code,
                BankTransaction.claim_status=="claimed_subledger")).scalars().all() if adv.employee_subledger_item_id else []
            valid=[tx for tx in bank_rows if posted(db,tx.journal_entry_id)]
            if out["state"]=="reimbursed" and adv.total_amount==item.amount and len(valid)==1 and valid[0].amount==item.amount:
                out.update(bank_tx_id=valid[0].id,bank_reference=valid[0].source_key)
            elif valid:
                out["bank_batch"]=True
    except AppError:
        # Reversed or changed finance facts are flagged instead of counted as verified.
        pass
    return out


def enrich(db, kind, target, project, data):
    links=[link_view(db,x,kind,target,project) for x in active_links(db,kind,target.id)]
    if kind=="expense" and target.payer_type!="employee":
        links+=expense_payment_views(db,target,project)
    data["finance_links"]=links
    verified=sum((Decimal(x["amount"]) for x in links if x["state"] in {"verified","reimbursed"}),ZERO)
    data["verified_amount"]=str(verified)
    data["finance_state"]=links[0]["state"] if kind!="funding" and links else ("verified" if links and all(x["state"]=="verified" for x in links) else "needs_review" if links else "unmatched")
    if kind=="expense":
        if target.payer_type!="employee":
            splits=db.execute(select(ExhibitionExpensePayerSplit).where(
                ExhibitionExpensePayerSplit.expense_id==target.id)).scalars().all() if target.payer_type=="mixed" else []
            acceptable={"verified","reimbursed"}
            if any(x["state"] not in acceptable for x in links) or verified>target.amount:
                data["finance_state"]="needs_review"
            elif verified+sum((s.amount for s in splits if s.payer_type=="employee" and s.reimbursement_intent=="self_paid"),ZERO)==target.amount and (links or splits):
                data["finance_state"]="verified"
            elif verified>ZERO:
                data["finance_state"]="partial_payment"
            else:
                data["finance_state"]="unmatched"
        elif not links:
            data["finance_state"]="self_paid" if target.reimbursement_status=="self_paid" else "awaiting_submission"
    if kind=="funding":
        outstanding=target.committed_amount-verified
        data["verified_outstanding"]=str(outstanding)
        if any(x["state"]!="verified" for x in links):
            data["arrival_status"]="needs_review"
        elif verified<=ZERO:
            data["arrival_status"]="unmatched"
        elif outstanding>ZERO:
            data["arrival_status"]="partial"
        elif outstanding<ZERO:
            data["arrival_status"]="excess"
        else:
            data["arrival_status"]="full"
    return data


def candidates(db, kind, target_id, after_id, u, split_id=None):
    require_finance(u)
    target, project=target_record(db,kind,target_id)
    guard_project(project)
    split=split_record(db,split_id,target.id) if split_id is not None and kind=="expense" else None
    finance_target=split_proxy(target,split) if split else target
    if kind=="payout" and target.cancelled_at:
        fail("PAYOUT_CANCELLED","已取消的付款计划不能匹配流水")
    entity,line,pid,currency=scope_values(target,project)
    result=[]
    if kind=="expense" and finance_target.payer_type=="employee":
        q=select(PersonalAdvanceItem,PersonalAdvance).join(PersonalAdvance,PersonalAdvance.id==PersonalAdvanceItem.advance_id).where(
            PersonalAdvance.entity_id==entity,PersonalAdvance.currency_code==currency,
            PersonalAdvanceItem.business_line_id==line, PersonalAdvanceItem.project_id==pid,
            PersonalAdvanceItem.amount==finance_target.amount,PersonalAdvanceItem.is_active_binding.is_(True),
            PersonalAdvanceItem.id>after_id,
            ~select(Link.id).where(Link.advance_item_id==PersonalAdvanceItem.id,Link.released_at.is_(None)).exists()
        ).order_by(PersonalAdvanceItem.id).limit(100)
        raw=db.execute(q).all()
        for item,adv in raw:
            try:
                inv,party=advance_check(db,finance_target,project,item,adv)
                result.append({"id":item.id,"reference":adv.advance_no,"date":adv.claim_date.isoformat(),
                    "amount":str(item.amount),"currency":currency,"counterparty":party.name,"split_id":split_id,
                    "invoice_no":inv.invoice_no,"state":reimbursement_state(db,adv)})
            except AppError:continue
        return {"items":result,"next_after_id":raw[-1][0].id if len(raw)==100 else None}
    q=select(BankTransaction).where(BankTransaction.entity_id==entity,BankTransaction.business_line_id==line,
        BankTransaction.currency_code==currency, BankTransaction.id>after_id,
        BankTransaction.claim_status.in_(["claimed_direct","claimed_subledger"]),
        or_(BankTransaction.project_id==pid,BankTransaction.project_id.is_(None)),
        ~select(Link.id).where(Link.bank_tx_id==BankTransaction.id,Link.released_at.is_(None)).exists())
    q=q.where(BankTransaction.direction==("in" if kind=="funding" else "out" if kind in {"expense","payout"} else target.direction))
    if kind in {"payment","payout"}:
        q=q.where(BankTransaction.amount==target.amount)
    elif kind=="expense":
        remaining=(finance_target.amount-split_reserved(db,split)) if split else (target.amount-reserved_expense(db,target))
        if remaining<=ZERO:return {"items":[],"next_after_id":None}
        q=q.where(BankTransaction.amount>ZERO,BankTransaction.amount<=remaining)
    raw=db.execute(q.order_by(BankTransaction.id).limit(100)).scalars().all()
    for tx in raw:
        try:
            accounts=bank_check(db,kind,finance_target,project,tx)
            result.append({"id":tx.id,"reference":tx.source_key,"date":tx.tx_date.isoformat(),"amount":str(tx.amount),
                "currency":currency,"counterparty":tx.counterparty_raw,"accounts":accounts,"split_id":split_id})
        except AppError:continue
    return {"items":result,"next_after_id":raw[-1].id if len(raw)==100 else None}


def create_link(db, p, u):
    require_finance(u)
    if not p.reason.strip():fail("REASON_REQUIRED","请填写核对依据",422)
    target,project=target_record(db,p.kind,p.target_id,True)
    guard_project(project)
    split=split_record(db,p.split_id,target.id,True) if p.split_id is not None and p.kind=="expense" else None
    finance_target=split_proxy(target,split) if split else target
    if p.kind=="expense" and target.payer_type=="mixed" and not split:
        fail("EXPENSE_SPLIT_REQUIRED","混合付款费用必须选择具体付款份额")
    entity,_,_,_=scope_values(target,project)
    if p.kind=="payout":
        from . import funding_settlement
        funding_settlement.validate_payout(db,project,target)
    existing=active_links(db,p.kind,target.id)
    if p.kind!="funding" and not (p.kind=="expense" and target.payer_type!="employee") and existing:
        fail("FINANCE_LINK_EXISTS","本业务记录已有关联")
    kwargs={p.kind+"_id":target.id,"reason":p.reason.strip(),"created_by":u.id}
    if p.kind=="expense" and finance_target.payer_type=="employee":
        item=db.execute(select(PersonalAdvanceItem).where(PersonalAdvanceItem.id==p.source_id).with_for_update()).scalar_one_or_none()
        if not item:fail("SOURCE_NOT_FOUND","报销明细不存在",404)
        adv=db.get(PersonalAdvance,item.advance_id)
        advance_check(db,finance_target,project,item,adv)
        guard_period(db,entity,adv.claim_date)
        kwargs["advance_item_id"]=item.id
        if db.execute(select(Link.id).where(Link.advance_item_id==item.id,Link.released_at.is_(None))).first():
            fail("SOURCE_ALREADY_LINKED","该报销明细已关联其他费用")
        if split:kwargs["expense_split_id"]=split.id
    else:
        tx=db.execute(select(BankTransaction).where(BankTransaction.id==p.source_id).with_for_update()).scalar_one_or_none()
        if not tx:fail("SOURCE_NOT_FOUND","银行流水不存在",404)
        bank_check(db,p.kind,finance_target,project,tx)
        guard_period(db,entity,tx.tx_date)
        if db.execute(select(Link.id).where(Link.bank_tx_id==tx.id,Link.released_at.is_(None))).first():
            fail("SOURCE_ALREADY_LINKED","该银行流水已关联其他投入或收付款")
        if p.kind=="expense":
            used=split_reserved(db,split) if split else reserved_expense(db,target)
            limit=finance_target.amount
            if used+tx.amount>limit:
                fail("EXPENSE_PAYMENT_OVERFLOW","关联付款累计超过该付款份额，不能重复或超额核对")
        if p.kind=="funding":
            total=sum((_bank_tx_amount(db,x.bank_tx_id) for x in existing),ZERO)
            if total+tx.amount>target.committed_amount:
                fail("FUNDING_OVERFLOW","已关联流水合计超过约定投入")
        kwargs["bank_tx_id"]=tx.id
        if split:kwargs["expense_split_id"]=split.id
    link=Link(**kwargs)
    db.add(link);db.flush()
    from .router import audit
    audit(db,u,"exhibition.finance.link","exhibition_finance_link",link.id,after=p.model_dump())
    result=link_view(db,link,p.kind,target,project)
    db.commit()
    return result


def release_link(db, link_id, p, u):
    require_finance(u)
    if not p.reason.strip():fail("REASON_REQUIRED","请填写解除原因",422)
    link=db.get(Link,link_id)
    if not link:fail("LINK_NOT_FOUND","财务关联不存在",404)
    kind=next(k for k in TARGETS if getattr(link,k+"_id") is not None)
    target,project=target_record(db,kind,getattr(link,kind+"_id"),True)
    guard_project(project)
    link=db.execute(select(Link).where(Link.id==link_id).with_for_update()).scalar_one()
    if link.released_at:return {"released":True}
    entity,_,_,_=scope_values(target,project)
    date=None
    if link.bank_tx_id is not None:
        tx=db.get(BankTransaction,link.bank_tx_id)
        date=tx.tx_date if tx is not None else None
    elif link.advance_item_id is not None:
        adv_item=db.get(PersonalAdvanceItem,link.advance_item_id)
        adv=db.get(PersonalAdvance,adv_item.advance_id) if adv_item is not None else None
        date=adv.claim_date if adv is not None else None
    if date is not None:
        guard_period(db,entity,date)
    if kind=="funding":
        from . import funding_settlement
        funding_settlement.guard_receipt_release(db,target,project,link)
    link.released_at=datetime.now(timezone.utc);link.released_by=u.id;link.release_reason=p.reason.strip()
    from .router import audit
    audit(db,u,"exhibition.finance.release","exhibition_finance_link",link.id,after={"reason":p.reason})
    db.commit()
    return {"released":True}
