from decimal import Decimal
from typing import Literal
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, insert, update, delete, and_, or_, func, literal
from sqlalchemy.orm import Session
from app.core.cache import get_or_set, invalidate as invalidate_cache
from app.core.database import get_db
from app.core.errors import AppError
from app.modules.foundation.deps import CurrentUser, get_current_user, require_roles
from app.modules.foundation.models import BusinessLine, Entity, User
from app.modules.foundation.service import write_audit_log
from app.modules.ledger.models import AccountingPeriod
from app.modules.ledger.service import ensure_period_open
from app.modules.evidence.invoice_projection import invoice_display_fields
from app.modules.treasury.models import Invoice, InvoiceLine
from . import invoice_drafts, invoice_batch
from .models import scope, targets, alloc, classify, revisions
from .rules import validate_splits, state
from app.modules.coffee.invoice_pool import coffee_lines, coffee_requires_claim, coffee_cap_expression, coffee_used_expression, coffee_pool_view

router = APIRouter(prefix="/api/v1/business-bridge", tags=["business-bridge"])
from .coffee_invoice_receipt import router as coffee_invoice_receipt_router
router.include_router(coffee_invoice_receipt_router)
FINANCE = ("owner","finance_approver","finance_clerk")
READ = (*FINANCE,"auditor","viewer")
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


def check_coffee_claim_scope(db,u,entity,line,write=True):
    if active_line(db,line).code!="coffee":
        fail("LINE_INVALID","仅咖啡业务可领取到采购订单",422)
    if set(u.roles)&set(FINANCE):
        return
    check_scope(db,u,entity,line,write)

def lock_invoice_families(db, ids):
    # PostgreSQL advisory locks serialize blue/red operations for the same family,
    # without locking unrelated invoice rows. Always acquire families in ID order.
    family_ids=db.execute(select(func.coalesce(Invoice.original_invoice_id,Invoice.id))
        .where(Invoice.id.in_(ids)).distinct()).scalars().all()
    for family in sorted(family_ids):
        db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended("workos:invoice-ownership:"+str(family),0))))


def _is_archived_invoice(db, inv) -> bool:
    from app.modules.ledger.archive_cutover import START, enabled
    return inv.period_ym < START and enabled(db, inv.entity_id)


def invoice(db, id, lock=False, *, check_archive=True):
    q=select(Invoice).where(Invoice.id==id)
    if lock:
        lock_invoice_families(db,[id])
        q=q.with_for_update()
    inv=db.execute(q).scalar_one_or_none()
    if not inv:fail("NOT_FOUND","发票不存在",404)
    if lock and check_archive:
        from app.modules.ledger.archive_cutover import check_period
        check_period(db, inv.entity_id, inv.period_ym)
    return inv

def version(db,id):
    return db.execute(select(revisions.c.version).where(revisions.c.invoice_id==id)).scalar_one_or_none() or 0

def guard(db,inv,expected,*,allow_unopened=False,check_period_open=True,manual_metadata=False,owner_label_only=False):
    if version(db,inv.id)!=expected:fail("STALE_VERSION","数据已经更新，请刷新后重试")
    if owner_label_only:
        return  # Manual business attribution only. No automatic claims or changes to vouchers.
    if inv.tax_status=="void":fail("VOID","作废发票不能归属")
    if check_period_open:
        # Lock the period row before changing classification, and respect the original ledger guard.
        period=db.execute(select(AccountingPeriod).where(AccountingPeriod.entity_id==inv.entity_id,AccountingPeriod.period_ym==inv.period_ym).with_for_update()).scalar_one_or_none()
        if period is not None or not allow_unopened:
            ensure_period_open(db,inv.entity_id,inv.issue_date)
    if manual_metadata and not check_period_open:
        return  # Metadata only. No ledger or invoice header writes.
    if inv.journal_entry_id is not None:
        fail("POSTED","已生成凭证的发票须走财务调整流程，不在这里改归属")
    from app.modules.ledger.historical_subject_snapshot import guard_posted_invoice_refs
    guard_posted_invoice_refs(db, [inv])

def guard_reimbursement(db, inv):
    from app.modules.treasury.models import PersonalAdvanceItem
    if db.execute(select(PersonalAdvanceItem.id).where(PersonalAdvanceItem.invoice_id==inv.id,
            PersonalAdvanceItem.is_active_binding.is_(True))).first():
        fail("INVOICE_BOUND_TO_ADVANCE","该发票已经关联报销单；先由财务处理报销更正，不可改项目归属")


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

def register_cache(db, invoices):
    """Request-scoped prefetch for the register. No cached data on write paths."""
    from collections import defaultdict
    from types import SimpleNamespace
    from app.modules.projects.models import ExhibitionInvoiceLink
    ids = [inv.id for inv in invoices]
    groups, children = defaultdict(list), defaultdict(list)
    alloc_columns = [column.name for column in alloc.columns]
    claim_count = (
        select(func.count())
        .select_from(classify)
        .where(classify.c.allocation_id == alloc.c.id, classify.c.active.is_(True))
        .correlate(alloc)
        .scalar_subquery()
    )
    # Resolve allocations, business lines, active-claim presence and coffee
    # pool quantities in one round trip instead of four separate lookups.
    page_rows = db.execute(
        select(
            alloc,
            BusinessLine.id.label("line_id"),
            BusinessLine.code.label("line_code"),
            BusinessLine.name.label("line_name"),
            claim_count.label("claim_count"),
            coffee_requires_claim().label("coffee_required"),
            coffee_cap_expression().label("coffee_cap"),
            coffee_used_expression().label("coffee_used"),
        )
        .join(BusinessLine, BusinessLine.id == alloc.c.business_line_id)
        .join(Invoice, Invoice.id == alloc.c.invoice_id)
        .where(alloc.c.invoice_id.in_(ids), alloc.c.active.is_(True))
        .order_by(alloc.c.id)
    ).mappings().all()
    allocations_page = []
    lines = {}
    coffee = {}
    coffee_caps = {}
    coffee_amounts = {}
    has_claims = False
    for row in page_rows:
        allocation = {name: row[name] for name in alloc_columns}
        allocations_page.append(allocation)
        groups[allocation["invoice_id"]].append(allocation)
        line_id = int(row["line_id"])
        if line_id not in lines:
            lines[line_id] = SimpleNamespace(id=line_id, code=row["line_code"], name=row["line_name"])
        if row["claim_count"]:
            has_claims = True
        if row["line_code"] == "coffee":
            coffee_caps[allocation["invoice_id"]] = Decimal(row["coffee_cap"] or 0)
        if row["coffee_required"]:
            coffee[allocation["invoice_id"]] = "claimed" if row["coffee_used"] >= row["coffee_cap"] else "unclaimed"
            coffee_amounts[allocation["invoice_id"]] = {
                "linked": str(row["coffee_used"]),
                "available": str(max(Decimal("0"), row["coffee_cap"] - row["coffee_used"])),
            }
    claims = rows(db, select(classify).where(classify.c.active.is_(True),
        classify.c.allocation_id.in_([a["id"] for a in allocations_page])).order_by(classify.c.id)) if has_claims else []
    for c in claims:
        children[c["allocation_id"]].append(c)
    links = {l.claim_id:l for l in db.scalars(select(ExhibitionInvoiceLink).where(
        ExhibitionInvoiceLink.claim_id.in_([c["id"] for c in claims])))} if claims else {}
    from app.modules.coffee.models import CoffeePurchaseFinanceLink, PurchaseSource
    coffee_orders = defaultdict(list)
    input_ids = [inv.id for inv in invoices if inv.direction == "input"]
    if input_ids:
        order_links = db.execute(select(CoffeePurchaseFinanceLink, PurchaseSource).join(
            PurchaseSource, PurchaseSource.id == CoffeePurchaseFinanceLink.purchase_source_id
        ).join(Invoice, Invoice.id == CoffeePurchaseFinanceLink.target_id).where(
            CoffeePurchaseFinanceLink.target_id.in_(input_ids),
            CoffeePurchaseFinanceLink.link_kind == "invoice",
            CoffeePurchaseFinanceLink.status.in_(("active", "pending_confirm")),
            CoffeePurchaseFinanceLink.entity_id == Invoice.entity_id,
            PurchaseSource.entity_id == Invoice.entity_id,
        ).order_by(CoffeePurchaseFinanceLink.id)).all()
        for link, source in order_links:
            coffee_orders[link.target_id].append({
                "link_id": link.id, "source_id": source.id,
                "order_no": source.platform_order_no, "platform_code": source.platform_code,
                "supplier_name": source.supplier_name, "status": link.status,
                "amount": str(link.linked_amount) if link.linked_amount is not None else None,
            })
    users = {c["created_by"] for c in claims} | {l.payer_user_id for l in links.values()}
    return dict(groups=groups,children=children,links=links,lines=lines,coffee=coffee,coffee_caps=coffee_caps,coffee_amounts=coffee_amounts,coffee_orders=coffee_orders,
        invoices={inv.id:inv for inv in invoices},
        users={u.id:u for u in db.scalars(select(User).where(User.id.in_(users)))} if users else {},
        targets={t["id"]:t for t in rows(db,select(targets).where(
            targets.c.id.in_([c["target_id"] for c in claims])))} if claims else {})


def _finance_register(db, invoices):
    """Batch prefetch for finance list/page/detail with identical per-row fields."""
    cache = register_cache(db, invoices)
    ids = [inv.id for inv in invoices]
    versions = {}
    item_names = {}
    if ids:
        # One round trip for revision versions and line item names.
        for iid, ver, name in db.execute(
            select(Invoice.id, revisions.c.version, InvoiceLine.item_name)
            .outerjoin(revisions, revisions.c.invoice_id == Invoice.id)
            .outerjoin(InvoiceLine, InvoiceLine.invoice_id == Invoice.id)
            .where(Invoice.id.in_(ids))
            .order_by(Invoice.id, InvoiceLine.line_no)
        ):
            iid = int(iid)
            if ver is not None:
                versions[iid] = int(ver)
            if name:
                item_names.setdefault(iid, []).append(str(name))
    cache["versions"] = versions
    cache["item_names"] = item_names
    cache["coffee_pool_fields"] = True
    return cache


def allocation_view(db,a,blocked=False,cache=None):
    children=cache["children"][a["id"]] if cache else classifications(db,a["id"])
    line=cache["lines"][a["business_line_id"]] if cache else db.get(BusinessLine,a["business_line_id"])
    try:
        status="assigned" if line.code=="shared" else state(a["net"],a["tax"],children)
    except ValueError:
        status="invalid"
    claimed=[]
    for child in children:
        if cache:
            t=cache["targets"].get(child["target_id"])
            owner=cache["users"].get(child["created_by"])
            invoice_link=cache["links"].get(child["id"]) if line.code=="exhibition" else None
            payer=cache["users"].get(invoice_link.payer_user_id) if invoice_link else None
        else:
            t=db.execute(select(targets.c.id,targets.c.code,targets.c.name,targets.c.kind).where(targets.c.id==child["target_id"])).mappings().first()
            owner=db.get(User,child["created_by"]) if child["created_by"] else None
            invoice_link=None
            if line.code=="exhibition":
                from app.modules.projects.models import ExhibitionInvoiceLink
                invoice_link=db.execute(select(ExhibitionInvoiceLink).where(
                    ExhibitionInvoiceLink.claim_id==child["id"])).scalar_one_or_none()
            payer=db.get(User,invoice_link.payer_user_id) if invoice_link and invoice_link.payer_user_id else None
        claimed.append({"claim_id":child["id"],"target_id":child["target_id"],"code":t["code"] if t else None,
            "name":t["name"] if t else None,"kind":t["kind"] if t else None,
            "net":str(child["net"]),"tax":str(child["tax"]),"reason":child["reason"],
            "account_id":invoice_link.account_id if invoice_link else None,
            "payer_type":invoice_link.payer_type if invoice_link else "company",
            "payer_user_id":invoice_link.payer_user_id if invoice_link else None,
            "payer_user_name":payer.display_name if payer else None,
            "reimbursement_intent":invoice_link.reimbursement_intent if invoice_link else "none",
            "claimed_at":child["created_at"].isoformat() if child["created_at"] else None,
            "claimed_by_name":getattr(owner,"display_name",None) if owner else None})
    claim_status="blocked_red" if blocked else ("claimed" if children else "unclaimed")
    view={**money_dict(a),"business_line_code":line.code,"business_line_name":line.name,
        "classification_status":status,"classifications":[money_dict(x) for x in children],
        "claim_status":claim_status,"claim_targets":claimed}
    if line.code=="coffee":
        inv=cache["invoices"][a["invoice_id"]] if cache else invoice(db,a["invoice_id"])
        if inv.direction=="input":
            if cache:
                view["claim_status"]="blocked_red" if blocked else cache["coffee"].get(inv.id,"not_required")
                if cache.get("coffee_pool_fields"):
                    eligible = not inv.is_red and inv.tax_status != "void" and inv.currency_code == "CNY"
                    cap = cache["coffee_caps"].get(inv.id, Decimal("0")) if eligible else Decimal("0")
                    active_orders = [o for o in cache["coffee_orders"].get(inv.id, []) if o["status"] == "active"]
                    used = sum(((Decimal(o["amount"]) if o["amount"] is not None and Decimal(o["amount"]) else Decimal("0"))
                                for o in active_orders), Decimal("0"))
                    view.update({
                        "coffee_allocated_amount": str(cap),
                        "coffee_linked_amount": str(used),
                        "coffee_available_amount": str(max(Decimal("0"), cap - used)),
                        "coffee_purchase_links": [
                            {"link_id": o["link_id"], "source_id": o["source_id"],
                             "order_no": o["order_no"], "platform_code": o["platform_code"],
                             "amount": str(Decimal(o["amount"]) if o["amount"] is not None and Decimal(o["amount"]) else Decimal("0"))}
                            for o in active_orders
                        ],
                    })
            else:
                view.update(coffee_pool_view(db,inv))
    return view

def red_blocked(inv):
    """A red invoice without its blue invoice cannot enter a project archive."""
    return bool(inv.is_red and inv.original_invoice_id is None)

def historical_categories_for(db, invoices):
    from app.modules.ledger.historical_invoice_categories import HistoricalInvoiceCategory as Category
    ids = [i.id for i in invoices]
    if not ids:
        return {}
    return {r.invoice_id: {"category": r.category, "source_voucher": r.source_voucher,
            "source_sha256": r.source_sha256}
            for r in db.scalars(select(Category).where(Category.invoice_id.in_(ids)))}


def finance_view(db,inv,historical_category=None,*,register=None):
    a=register["groups"][inv.id] if register else allocations(db,inv.id)
    try:
        remaining=validate_splits(inv.amount_excl_tax,inv.tax_amount,a)
        status=state(inv.amount_excl_tax,inv.tax_amount,a)
    except ValueError:
        remaining=(inv.amount_excl_tax-sum((x["net"] for x in a),Decimal(0)),inv.tax_amount-sum((x["tax"] for x in a),Decimal(0)))
        status="invalid"
    if register and "item_names" in register:
        item_names=register["item_names"].get(inv.id, [])
    else:
        item_names=[] if register else db.execute(select(InvoiceLine.item_name).where(InvoiceLine.invoice_id==inv.id).order_by(InvoiceLine.line_no)).scalars().all()
    item_summary="；".join([x for x in item_names if x]) or inv.remark or "—"
    views=[allocation_view(db,x,red_blocked(inv),register) for x in a]
    claims=[t for v in views for t in v["claim_targets"]]
    shared_only=bool(views) and all(v["business_line_code"]=="shared" for v in views)
    if inv.direction=="output" and not any(v["business_line_code"]=="exhibition" for v in views): claim_status="not_required"
    elif red_blocked(inv): claim_status="blocked_red"
    elif not views: claim_status="unassigned_business"
    elif shared_only or (views and all(v["business_line_code"]=="shared" or (v["business_line_code"]=="coffee" and v["claim_status"]=="not_required") for v in views)): claim_status="not_required"
    elif status=="assigned" and all((v["claim_status"] in {"claimed","not_required"} if v["business_line_code"]=="coffee" else bool(v["claim_targets"]) or v["business_line_code"]=="shared" or (inv.direction=="output" and v["business_line_code"]!="exhibition")) for v in views): claim_status="claimed"
    else: claim_status="available"
    first=claims[0] if claims else None
    purchase_refs=[p for v in views for p in v.get("coffee_purchase_links",[])]
    if register is None:
        version_value=version(db,inv.id)
    elif "versions" in register:
        version_value=register["versions"].get(inv.id,0)
    else:
        version_value=None
    return {"id":inv.id,"entity_id":inv.entity_id,"invoice_no":inv.invoice_no,"invoice_type":inv.invoice_type,"direction":inv.direction,
        "issue_date":inv.issue_date,"counterparty_name":inv.counterparty_name,"currency":inv.currency_code,
        "voucher_batch_enabled":True,"voucher_ap_enabled":True,"tax_status":inv.tax_status,"tax_cert_period_ym":inv.tax_cert_period_ym,"tax_cert_note":inv.tax_cert_note,"party_id":inv.party_id,"journal_entry_id":inv.journal_entry_id,"item_summary":item_summary,"is_red":inv.is_red,"original_invoice_no":inv.original_invoice_no,
        "net":str(inv.amount_excl_tax),"tax":str(inv.tax_amount),"total":str(inv.total_amount),
        "remaining_net":str(remaining[0]),"remaining_tax":str(remaining[1]),"version":version_value,
        "assignment_status":status,"legacy_business_line_id":inv.business_line_id,
        "legacy_only":not a and inv.business_line_id is not None,
        "business_line_name":"/".join(dict.fromkeys([v["business_line_name"] for v in views])) or None,
        "claim_status":claim_status,
        "claimed_project_id":first["target_id"] if first else None,
        "claimed_project_code":first["code"] if first else (" / ".join(p["order_no"] for p in purchase_refs) or None),
        "claimed_project_name":first["name"] if first else ("咖啡采购" if purchase_refs else None),
        "claimed_at":first["claimed_at"] if first else None,
        "claimed_by_name":first["claimed_by_name"] if first else None,
        "historical_category":historical_category,"allocations":views}


def raw_invoice_fields_for(db, invoices, storage=None):
    return invoice_display_fields(db, invoices, storage)

def claimed_exists():
    return select(classify.c.id).select_from(classify).join(alloc,classify.c.allocation_id==alloc.c.id).where(
        alloc.c.invoice_id==Invoice.id,alloc.c.active.is_(True),classify.c.active.is_(True)).exists()

def blue_claim(db, inv, line_id):
    if not inv.is_red or not inv.original_invoice_id:
        return None
    blue = invoice(db, inv.original_invoice_id)
    if blue.is_red or blue.entity_id != inv.entity_id or blue.direction != inv.direction:
        fail("RED_ORIGINAL_INVALID", "原蓝票主体或方向不匹配")
    source = next((a for a in allocations(db, blue.id) if a["business_line_id"] == line_id), None)
    claims = classifications(db, source["id"]) if source else []
    if len(claims) != 1:
        return None
    return claims[0]


def validate_red_claim(db, inv, a, source):
    others=rows(db,select(classify.c.net,classify.c.tax).join(alloc,alloc.c.id==classify.c.allocation_id)
        .join(Invoice,Invoice.id==alloc.c.invoice_id)
        .where(Invoice.original_invoice_id==inv.original_invoice_id,Invoice.id!=inv.id,
        alloc.c.business_line_id==a["business_line_id"],alloc.c.active.is_(True),classify.c.active.is_(True)))
    validate_splits(-source["net"],-source["tax"],[*others,a])


def inherit_red_claims(db, inv, u):
    """Use the RED allocation's own signed amount, not the full blue amount."""
    if not inv.is_red or not inv.original_invoice_id:
        return []
    created = []
    for red in allocations(db, inv.id):
        if inv.direction == "output" and active_line(db,red["business_line_id"]).code != "exhibition":
            continue
        source = blue_claim(db, inv, red["business_line_id"])
        if not source or classifications(db, red["id"]):
            continue
        if (abs(red["net"])>abs(source["net"]) or abs(red["tax"])>abs(source["tax"])):
            fail("RED_ALLOCATION_OVER_BLUE","红票分配金额超过同业务线蓝票领取金额")
        validate_red_claim(db,inv,red,source)
        db.execute(insert(classify).values(allocation_id=red["id"], target_id=source["target_id"],
            net=red["net"], tax=red["tax"], reason="红票继承原蓝票领取", created_by=u.id))
        created.append({"target_id":source["target_id"], "net":str(red["net"]), "tax":str(red["tax"])})
    return created


def finance_conditions(direction,entity_id=None,assignment="all",business_line_id=None,
        claim_status=None,target_id=None,search="",year=None):
    conds=[Invoice.direction==direction]
    if entity_id is not None:conds.append(Invoice.entity_id==entity_id)
    if year is not None:conds.append(Invoice.period_ym.like(f"{year}-%"))
    if search.strip():
        term=search.strip()
        escaped=term.replace("\\","\\\\").replace("%","\\%").replace("_","\\_")
        pat=f"%{escaped}%"
        line_match=select(InvoiceLine.invoice_id).where(InvoiceLine.item_name.ilike(pat,escape="\\"))
        conds.append(or_(Invoice.invoice_no.ilike(pat,escape="\\"),Invoice.counterparty_name.ilike(pat,escape="\\"),
            Invoice.remark.ilike(pat,escape="\\"),Invoice.id.in_(line_match)))
    active=select(alloc.c.id).where(alloc.c.invoice_id==Invoice.id,alloc.c.active.is_(True)).exists()
    sums=lambda col: select(func.coalesce(func.sum(col),0)).where(alloc.c.invoice_id==Invoice.id,alloc.c.active.is_(True)).scalar_subquery()
    complete=and_(sums(alloc.c.net)==Invoice.amount_excl_tax,sums(alloc.c.tax)==Invoice.tax_amount)
    if assignment=="unassigned":conds.append(~active)
    elif assignment=="partial":conds.append(active);conds.append(~complete)
    elif assignment=="assigned":conds.append(active);conds.append(complete)
    if business_line_id is not None:
        conds.append(select(alloc.c.id).where(alloc.c.invoice_id==Invoice.id,alloc.c.active.is_(True),
            alloc.c.business_line_id==business_line_id).exists())
    if target_id is not None:
        conds.append(select(classify.c.id).select_from(classify).join(alloc,classify.c.allocation_id==alloc.c.id).where(
            alloc.c.invoice_id==Invoice.id,alloc.c.active.is_(True),classify.c.active.is_(True),
            classify.c.target_id==target_id).exists())
    blocked=and_(Invoice.is_red.is_(True),Invoice.original_invoice_id.is_(None))
    shared_lines=select(BusinessLine.id).where(BusinessLine.code=="shared")
    meeting_lines=select(BusinessLine.id).where(BusinessLine.code=="exhibition")
    generic_requires_claim=or_(and_(Invoice.direction=="input",alloc.c.business_line_id.notin_(shared_lines),
            alloc.c.business_line_id.notin_(coffee_lines())),and_(Invoice.direction=="output",alloc.c.business_line_id.in_(meeting_lines)))
    coffee_required=coffee_requires_claim()
    requires_claim=or_(generic_requires_claim,coffee_required)
    nonshared=select(alloc.c.id).where(alloc.c.invoice_id==Invoice.id,alloc.c.active.is_(True),requires_claim).exists()
    generic_unclaimed=~select(classify.c.id).where(classify.c.allocation_id==alloc.c.id,classify.c.active.is_(True)).exists()
    unclaimed_nonshared=select(alloc.c.id).where(alloc.c.invoice_id==Invoice.id,alloc.c.active.is_(True),
        or_(and_(generic_requires_claim,generic_unclaimed),
            and_(coffee_required,coffee_used_expression()<coffee_cap_expression()))).exists()
    meeting=select(alloc.c.id).where(alloc.c.invoice_id==Invoice.id,alloc.c.active.is_(True),
        alloc.c.business_line_id.in_(meeting_lines)).exists()
    claimable=or_(Invoice.direction=="input",and_(Invoice.direction=="output",meeting))
    if claim_status=="unassigned_business":conds.extend([Invoice.direction=="input",~active,~blocked])
    elif claim_status=="available":conds.extend([claimable,active,nonshared,or_(unclaimed_nonshared,~complete),~blocked])
    elif claim_status=="claimed":conds.extend([claimable,nonshared,~unclaimed_nonshared,complete,~blocked])
    elif claim_status=="blocked_red":conds.extend([claimable,blocked])
    elif claim_status=="not_required":conds.append(or_(and_(Invoice.direction=="output",~meeting),and_(Invoice.direction=="input",active,~nonshared,~blocked)))
    return conds

@router.get("/finance/invoices")
def finance_list(direction:str=Query(pattern="^(input|output)$"),entity_id:int|None=None,
        assignment:str=Query("all",pattern="^(all|unassigned|partial|assigned)$"),
        business_line_id:int|None=None,
        claim_status:str|None=Query(None,pattern="^(unassigned_business|available|claimed|blocked_red|not_required)$"),
        target_id:int|None=None,
        after_id:int=0,limit:int=Query(100,ge=1,le=200),db:Session=Depends(get_db),u:CurrentUser=Depends(require_roles(*READ))):
    conds=finance_conditions(direction,entity_id,assignment,business_line_id,claim_status,target_id)
    q=select(Invoice).where(*conds,Invoice.id>after_id)
    invoices=list(db.execute(q.order_by(Invoice.id).limit(limit)).scalars())
    categories=historical_categories_for(db,invoices)
    register=_finance_register(db,invoices)
    return [finance_view(db,i,categories.get(i.id),register=register) for i in invoices]

@router.get("/finance/invoices/page")
def finance_page(direction:str=Query(pattern="^(input|output)$"),entity_id:int|None=None,
        assignment:str=Query("all",pattern="^(all|unassigned|partial|assigned)$"),
        business_line_id:int|None=None,
        claim_status:str|None=Query(None,pattern="^(unassigned_business|available|claimed|blocked_red|not_required)$"),
        search:str=Query("",max_length=120),year:int|None=Query(None,ge=1900,le=9999),
        page:int=Query(1,ge=1),page_size:int=Query(20,ge=1,le=100),
        db:Session=Depends(get_db),u:CurrentUser=Depends(require_roles(*READ))):
    conds=finance_conditions(direction,entity_id,assignment,business_line_id,claim_status,None,search,year)
    total=db.execute(select(func.count(Invoice.id)).where(*conds)).scalar_one()
    invoices=db.execute(select(Invoice).where(*conds).order_by(Invoice.issue_date.desc(),Invoice.id.desc())
        .offset((page-1)*page_size).limit(page_size)).scalars().all()
    raw_fields=raw_invoice_fields_for(db,invoices)
    red_refs:dict[int,list[tuple[str,Decimal]]]={}
    if invoices:
        for origin_id,red_no,amount in db.execute(select(Invoice.original_invoice_id,Invoice.invoice_no,Invoice.total_amount).where(
                Invoice.original_invoice_id.in_([inv.id for inv in invoices]),Invoice.is_red.is_(True),Invoice.tax_status!="void")).all():
            if origin_id is not None:red_refs.setdefault(origin_id,[]).append((red_no,abs(Decimal(amount))))
    categories=historical_categories_for(db,invoices)
    register=_finance_register(db,invoices)
    items=[]
    for inv in invoices:
        view=finance_view(db,inv,categories.get(inv.id),register=register)
        view["raw_invoice_fields"]=raw_fields.get((inv.import_batch_id,inv.invoice_no),{}) if inv.import_batch_id is not None else {}
        refs=red_refs.get(inv.id,[])
        offset=sum((amount for _,amount in refs),Decimal("0"))
        view["red_offset_status"]="red" if inv.is_red else ("none" if offset<=0 else "full" if offset>=Decimal(inv.total_amount) else "partial")
        view["red_offset_invoice_nos"]=[number for number,_ in refs]
        items.append(view)
    return {"items":items,"total":total,"scope_total":total,
        "page":page,"page_size":page_size}

@router.get("/finance/invoices/{invoice_id}")
def finance_detail(invoice_id:int,db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    if not (set(u.roles) & set(READ)) and "ops_clerk" not in u.roles:
        fail("FORBIDDEN", "当前账号无权查看发票详情", 403)
    inv=invoice(db,invoice_id)
    if not (set(u.roles) & set(READ)):
        from app.modules.treasury.router import _authorize_scoped_invoice_read
        _, scoped_conds = _authorize_scoped_invoice_read(db, u, entity_id=inv.entity_id)
        if not db.scalar(select(Invoice.id).where(Invoice.id == inv.id, *scoped_conds)):
            fail("FORBIDDEN", "无该经营主体和业务线发票查看权限", 403)
    categories=historical_categories_for(db,[inv])
    register=_finance_register(db,[inv])
    result = finance_view(db,inv,categories.get(inv.id),register=register)
    result["archive_readonly"] = _is_archived_invoice(db, inv)
    result["can_add_owner"] = not result["allocations"] and inv.business_line_id is None
    if inv.is_red:
        result["original_invoice_id"] = inv.original_invoice_id
        if inv.original_invoice_id:
            result["original_lines"] = [a["business_line_id"] for a in allocations(db, inv.original_invoice_id)]
        if inv.original_invoice_id:
            result["original_invoice_no"] = db.scalar(select(Invoice.invoice_no).where(
                Invoice.id == inv.original_invoice_id, Invoice.entity_id == inv.entity_id,
                Invoice.direction == inv.direction))
        elif not inv.original_invoice_no:
            from app.modules.treasury.service import invoice_pair_hints
            from app.modules.treasury.invoice_anomalies import extract_original_ref
            result["original_invoice_no"] = extract_original_ref(inv.remark)[1]
            if not result["original_invoice_no"]:
                result["blue_candidates"] = invoice_pair_hints(db, [inv.id]).get(inv.id, [])[:5]
    return result

@router.put("/finance/invoices/{invoice_id}/allocations")
def assign(invoice_id:int,p:Assign,db:Session=Depends(get_db),u:CurrentUser=Depends(require_roles(*FINANCE))):
    inv=invoice(db,invoice_id,True,check_archive=False)
    replace_allocations(db, inv, p, u, manual=True)
    result=finance_view(db,inv)
    db.commit()
    return result


def replace_allocations(db, inv, p, u, *, match_purchase=True, manual=False):
    """All finance ownership entrypoints call this in their ONE transaction."""
    archived = _is_archived_invoice(db, inv)
    label_only = manual and (inv.tax_status == "void" or inv.journal_entry_id is not None)
    guard(db,inv,p.version,check_period_open=not archived,manual_metadata=manual,owner_label_only=label_only)
    if not p.reason.strip():fail("REASON","请填写变更原因",422)
    data=[x.model_dump() for x in p.splits]
    if len({x.business_line_id for x in p.splits})!=len(p.splits):fail("DUPLICATE","每个业务线只能有一条分配",422)
    validate_splits(inv.amount_excl_tax,inv.tax_amount,data)
    for x in p.splits:active_line(db,x.business_line_id)
    different_origin = False
    if inv.is_red and inv.original_invoice_id is not None:
        origin={o["business_line_id"] for o in allocations(db,inv.original_invoice_id)}
        if origin and any(x["business_line_id"] not in origin for x in data):
            different_origin = True
            if not manual:
                fail("RED_LINE_INHERIT","自动分配须跟随原蓝票业务线",409)
    old=allocations(db,inv.id)
    if archived and not manual:
        if not data:
            fail("ARCHIVED_PERIOD", "柠檬云历史期间只读，不可清除历史发票归属")
        if old or inv.business_line_id is not None:
            fail("ARCHIVED_PERIOD", "历史发票已有归属，保留原记录")
    before = sorted((x["business_line_id"], x["net"], x["tax"]) for x in old)
    after = sorted((x["business_line_id"], x["net"], x["tax"]) for x in data)
    remaining = validate_splits(inv.amount_excl_tax, inv.tax_amount, data)
    mirror = data[0]["business_line_id"] if len(data)==1 and remaining==(Decimal(0),Decimal(0)) else None
    if before==after and (archived or inv.business_line_id==mirror):
        return
    guard_reimbursement(db,inv)
    # A live coffee purchase association is protected exactly like a project claim.
    from app.modules.coffee.models import CoffeePurchaseFinanceLink
    coffee_ids=set(db.scalars(coffee_lines()).all())
    old_coffee=[(x["business_line_id"], x["net"], x["tax"]) for x in old if x["business_line_id"] in coffee_ids]
    new_coffee=[(x["business_line_id"], x["net"], x["tax"]) for x in data if x["business_line_id"] in coffee_ids]
    if old_coffee and old_coffee!=new_coffee and db.execute(select(CoffeePurchaseFinanceLink.id).where(
            CoffeePurchaseFinanceLink.target_id==inv.id,CoffeePurchaseFinanceLink.link_kind=="invoice",
            CoffeePurchaseFinanceLink.status=="active")).first():
        fail("COFFEE_PURCHASE_LINKED","已有咖啡采购领取，请先解除采购财务关联，再调整会计分配")
    # Do not erase a project's work silently. Finance must first ask that project to revoke its own classifications.
    if any(classifications(db,a["id"]) for a in old):fail("CLASSIFIED","已有项目分类，请先由项目撤回内部分类")
    db.execute(update(alloc).where(alloc.c.invoice_id==inv.id,alloc.c.active.is_(True)).values(active=False))
    for x in data:db.execute(insert(alloc).values(invoice_id=inv.id,**x,reason=p.reason,created_by=u.id))
    if not archived:
        inv.business_line_id=mirror
    db.flush()
    inherited=[] if label_only else inherit_red_claims(db,inv,u)
    bump(db,inv.id,p.version)
    after_snapshot={"allocations":data,"reason":p.reason,"red_inherited_claims":inherited}
    if label_only:
        after_snapshot["owner_label_only"] = True
    if different_origin:
        after_snapshot["manual_red_override"] = True
    if archived:
        after_snapshot["archived_supplementary"]=True
    audit(db,u,"invoice.allocate",inv.id,{"allocations":old},after_snapshot)
    if label_only:
        return
    if match_purchase and not archived and new_coffee and inv.direction == "input" and not inv.is_red and inv.tax_status != "void":
        from app.core.finance_hooks import emit_finance_evidence
        emit_finance_evidence(
            db,
            entity_id=inv.entity_id,
            kind="invoice_allocation",
            records=[{"text": inv.remark or "", "amount": inv.total_amount, "date": inv.issue_date, "invoice_id": inv.id}],
            actor_id=u.id,
        )
    if not inv.is_red and mirror is not None:
        linked_reds = db.scalars(
            select(Invoice)
            .where(
                Invoice.entity_id == inv.entity_id,
                Invoice.direction == inv.direction,
                Invoice.original_invoice_id == inv.id,
                Invoice.is_red.is_(True),
                Invoice.tax_status != "void",
                Invoice.journal_entry_id.is_(None),
            )
            .order_by(Invoice.id)
            .with_for_update()
        ).all()
        for red in linked_reds:
            red_allocs = allocations(db, red.id)
            if red_allocs and (len(red_allocs) > 1 or red_allocs[0].get("reason") != "红票自动跟随原蓝票归属" or classifications(db, red_allocs[0]["id"])):
                continue
            try:
                with db.begin_nested():
                    replace_allocations(
                        db,
                        red,
                        Assign(
                            version=version(db, red.id),
                            reason="红票自动跟随原蓝票归属",
                            splits=[Split(business_line_id=mirror, net=red.amount_excl_tax, tax=red.tax_amount)],
                        ),
                        u,
                        match_purchase=False,
                        manual=manual,
                    )
            except AppError:
                continue


def assign_whole_invoice(db, inv, line_id, u, *, manual=False):
    old=allocations(db,inv.id)
    # A shortcut must never flatten an existing split/partial allocation.
    if len(old)>1 or (old and state(inv.amount_excl_tax,inv.tax_amount,old)!="assigned"):
        fail("USE_SPLIT_EDITOR","已有拆分或部分归属，请使用分配/撤回明细")
    splits=[] if line_id is None else [Split(business_line_id=line_id,net=inv.amount_excl_tax,tax=inv.tax_amount)]
    replace_allocations(db,inv,Assign(version=version(db,inv.id),reason="财务台账归属调整",splits=splits),u,manual=manual)

@router.get("/project/inbox")
def inbox(entity_id:int,business_line_id:int,claim:str=Query("all",pattern="^(all|claimed|unclaimed|blocked_red)$"),
        counterparty:str=Query("",max_length=120),
        after_id:int=0,limit:int=Query(100,ge=1,le=200),direction:str=Query("input",pattern="^(input|output)$"),db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    # 公共分摊由财务直接归属，不进入任何项目的发票池。
    line_code=active_line(db,business_line_id).code
    if not (line_code=="coffee" and set(u.roles)&set(FINANCE)):
        check_scope(db,u,entity_id,business_line_id)
    if line_code=="shared":return []
    coffee_sales_read_only = direction == "output" and line_code == "coffee" and claim == "all"
    if direction=="output" and line_code!="exhibition" and not coffee_sales_read_only:fail("OUTPUT_CLAIM_SCOPE","咖啡销项仅支持全部归属发票只读查看，其他业务仅会务开放销项领取",422)
    q=select(alloc).join(Invoice,Invoice.id==alloc.c.invoice_id).where(Invoice.entity_id==entity_id,
      Invoice.direction==direction,
      alloc.c.business_line_id==business_line_id,alloc.c.active.is_(True),alloc.c.id>after_id)
    if counterparty.strip():
        escaped=counterparty.strip().replace("\\","\\\\").replace("%","\\%").replace("_","\\_")
        q=q.where(Invoice.counterparty_name.ilike(f"%{escaped}%",escape="\\"))
    if line_code=="exhibition" and not set(u.roles)&set(FINANCE):
        from app.modules.projects.models import ExhibitionCostTarget
        private=select(classify.c.id).join(ExhibitionCostTarget,ExhibitionCostTarget.target_id==classify.c.target_id).where(
            classify.c.allocation_id==alloc.c.id,classify.c.active.is_(True),
            ExhibitionCostTarget.kind=="personal",ExhibitionCostTarget.person_user_id!=u.id).exists()
        q=q.where(~private)
    taken=select(classify.c.id).where(classify.c.allocation_id==alloc.c.id,classify.c.active.is_(True)).exists()
    blocked=and_(Invoice.is_red.is_(True),Invoice.original_invoice_id.is_(None))
    if line_code=="coffee" and direction=="input":
        if claim=="claimed": q=q.where(coffee_requires_claim(),coffee_used_expression()>=coffee_cap_expression())
        elif claim=="unclaimed": q=q.where(coffee_requires_claim(),coffee_used_expression()<coffee_cap_expression())
        elif claim=="blocked_red": q=q.where(blocked)
    else:
        if claim=="claimed": q=q.where(taken,~blocked)
        elif claim=="unclaimed": q=q.where(~taken,~blocked)
        elif claim=="blocked_red": q=q.where(blocked)
    page=rows(db,q.order_by(alloc.c.id).limit(limit))
    # 红冲状态与「发票税务」台账同口径：蓝票按被有效红票冲减的金额判定部分/全额红冲。
    red_refs:dict[int,list[tuple[str,Decimal]]]={}
    if page:
        for orig_id,red_no,red_amt in db.execute(select(Invoice.original_invoice_id,Invoice.invoice_no,Invoice.total_amount).where(
                Invoice.original_invoice_id.in_([a["invoice_id"] for a in page]),
                Invoice.is_red.is_(True),Invoice.tax_status!="void")).all():
            if orig_id is None: continue
            red_refs.setdefault(orig_id,[]).append((red_no,abs(Decimal(red_amt))))
    if not page:
        return []
    # All lookups below are scoped to this page. Merge Invoice + Entity + revisions + JournalEntry
    # into a single round trip and reuse cached chart-of-accounts & register_cache coffee links.
    from app.modules.ledger.models import JournalEntry
    from app.modules.ledger.monthly_bookkeeper import has_invoice_account_column
    from app.modules.ledger.historical_subject_snapshot import read_subject_snapshot, matching_invoice_rows
    from app.modules.treasury import service as treasury_service

    invoice_ids = {a["invoice_id"] for a in page}
    invoices: dict[int, Invoice] = {}
    entity_names: dict[int, str] = {}
    revision_map: dict[int, int] = {}
    je_map: dict[int, tuple[str, str, str]] = {}
    for inv_obj, ent_name, rev_ver, j_id, j_no, j_st, j_py in db.execute(
        select(
            Invoice,
            Entity.name,
            revisions.c.version,
            JournalEntry.id,
            JournalEntry.entry_no,
            JournalEntry.status,
            JournalEntry.period_ym,
        )
        .join(Entity, Entity.id == Invoice.entity_id)
        .outerjoin(revisions, revisions.c.invoice_id == Invoice.id)
        .outerjoin(JournalEntry, JournalEntry.id == Invoice.journal_entry_id)
        .where(Invoice.id.in_(invoice_ids))
    ).all():
        invoices[inv_obj.id] = inv_obj
        entity_names[inv_obj.entity_id] = ent_name
        if rev_ver is not None:
            revision_map[inv_obj.id] = int(rev_ver)
        if j_id is not None:
            je_map[int(j_id)] = (str(j_no), str(j_st), str(j_py))

    cache = register_cache(db, list(invoices.values()))
    line_items = {}
    for iid, name, rate in db.execute(select(InvoiceLine.invoice_id, InvoiceLine.item_name,
            InvoiceLine.tax_rate).where(InvoiceLine.invoice_id.in_(invoice_ids))
            .order_by(InvoiceLine.invoice_id, InvoiceLine.line_no)):
        line_items.setdefault(iid, []).append((name, rate))
    has_acc_col = has_invoice_account_column(db)
    acc_map, _ = treasury_service._get_account_maps(db) if has_acc_col else ({}, {})
    snap_by_inv = {}
    for eid_val in {i.entity_id for i in invoices.values()}:
        ename = entity_names.get(eid_val)
        if not ename:
            continue
        try:
            snap = read_subject_snapshot(eid_val, ename, db=db)
        except (ValueError, OSError):
            snap = None
        if snap:
            snap_by_inv.update(matching_invoice_rows(snap, [i for i in invoices.values() if i.entity_id == eid_val]))
    import re as _re
    _biz_re = _re.compile(r"^(140[35]|1601|5001|5051|5301|540[12]|560[123]|5711)")
    def _snap_label(row):
        if not row:
            return None, None
        vc = row.get("voucher_context") or []
        vref = f"{vc[0].get('period','')} · {vc[0].get('number','')}" if vc else None
        grp = row.get("group_match")
        if grp:
            tag = "推断 · " if "推断" in str(grp.get("status", "")) else "云端 · "
            return f"{tag}{grp.get('subject_code','')} {grp.get('subject_name','')}".strip(), vref or f"{grp.get('period','')} · {grp.get('voucher_no','')}"
        subs = row.get("subjects") or row.get("subject_candidates") or []
        if subs:
            biz = [l for l in subs if _biz_re.match(str(l.get("subject_code", "")))]
            disp = biz or subs
            names = list(dict.fromkeys(str(l.get("subject_name", "")).strip() for l in disp))
            label = f"涉及 {len(names)} 个科目" if len(names) > 1 else names[0]
            return f"云端 · {label}", vref
        linked = row.get("linked_voucher_lines") or []
        biz = {str(l.get("subject_code", "")) for l in linked if _biz_re.match(str(l.get("subject_code", "")))}
        if len(biz) > 1:
            return f"柠檬云多科目（{len(biz)}）", vref
        if vref:
            return "已关联 · 待核对", vref
        return None, None
    coffee_views = {}
    if line_code == "coffee" and direction == "input":
        for iid, inv in invoices.items():
            active_orders = [o for o in cache["coffee_orders"].get(iid, []) if o["status"] == "active"]
            cap = cache["coffee_caps"].get(iid, Decimal("0")) or Decimal("0")
            if inv.is_red or inv.tax_status == "void" or inv.currency_code != "CNY":
                cap = Decimal("0")
            used = sum((Decimal(o["amount"] or "0") for o in active_orders), Decimal("0"))
            available = max(Decimal("0"), cap - used)
            status = ("blocked_red" if red_blocked(inv) else "not_required" if cap <= 0
                      else "unclaimed" if available > 0 else "claimed")
            coffee_views[iid] = {"claim_status": status, "coffee_allocated_amount": str(cap),
                "coffee_linked_amount": str(used), "coffee_available_amount": str(available),
                "coffee_purchase_links": [{"link_id": o["link_id"], "source_id": o["source_id"],
                    "order_no": o["order_no"], "platform_code": o["platform_code"],
                    "amount": str(Decimal(o["amount"] or "0"))} for o in active_orders]}
    result = []
    for a in page:
        i = invoices[a["invoice_id"]]
        lines = line_items.get(i.id, [])
        item_summary = "；".join(name for name, _ in lines if name) or i.remark or "—"
        tax_rates = sorted(set(str(rate) for _, rate in lines if rate is not None))
        view = allocation_view(db, a, red_blocked(i), cache)
        if i.id in coffee_views:
            view.update(coffee_views[i.id])
        if coffee_sales_read_only:
            view["claim_status"] = "not_required"
        refs = red_refs.get(i.id, [])
        flushed = sum((x[1] for x in refs), Decimal("0"))
        if i.is_red:
            red_status, red_flushed = "red", abs(Decimal(i.total_amount))
        elif flushed <= Decimal("0"):
            red_status, red_flushed = "none", Decimal("0")
        elif flushed >= Decimal(i.total_amount):
            red_status, red_flushed = "full", flushed
        else:
            red_status, red_flushed = "partial", flushed
        ov_aid = getattr(i, "accounting_account_id", None) if has_acc_col else None
        ov_pair = acc_map.get(ov_aid) if ov_aid else None
        je_info = je_map.get(i.journal_entry_id) if i.journal_entry_id else None
        cloud_label, cloud_vref = _snap_label(snap_by_inv.get(i.id))
        result.append({**view, "invoice_id": i.id, "invoice_no": i.invoice_no, "direction": i.direction,
            "issue_date": i.issue_date, "counterparty_name": i.counterparty_name, "currency": i.currency_code,
            "entity_id": i.entity_id, "entity_name": entity_names.get(i.entity_id, f"主体 #{i.entity_id}"),
            "item_summary": item_summary, "tax_rates": tax_rates,
            "assignment_status": view["classification_status"], "tax_status": i.tax_status,
            "red_offset_status": red_status, "red_flushed_amount": str(red_flushed),
            "red_offset_invoice_nos": [x[0] for x in refs], "is_red": i.is_red,
            "original_invoice_no": i.original_invoice_no, "version": revision_map.get(i.id, 0),
            "accounting_account_id": ov_aid,
            "accounting_account_code": ov_pair[0] if ov_pair else None,
            "accounting_account_name": ov_pair[1] if ov_pair else None,
            "journal_entry_id": i.journal_entry_id,
            "journal_entry_no": je_info[0] if je_info else None,
            "journal_entry_status": je_info[1] if je_info else None,
            "journal_entry_period_ym": je_info[2] if je_info else None,
            "cloud_subject_label": cloud_label,
            "cloud_voucher_ref": cloud_vref})
    return result


@router.get("/project/coffee-purchase-sources")
def list_coffee_claim_sources(entity_id:int,business_line_id:int,search:str=Query("",max_length=120),
        db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    check_scope(db,u,entity_id,business_line_id)
    if active_line(db,business_line_id).code!="coffee":
        fail("LINE_INVALID","仅咖啡业务可领取到采购订单",422)
    from app.modules.coffee.models import PurchaseSource, GoodsReceipt
    posted=select(GoodsReceipt.id).where(GoodsReceipt.purchase_source_id==PurchaseSource.id,
        GoodsReceipt.entity_id==entity_id,GoodsReceipt.status=="posted").exists()
    q=select(PurchaseSource).where(PurchaseSource.entity_id==entity_id,posted)
    if search.strip():
        q=q.where(or_(PurchaseSource.platform_order_no.contains(search.strip(),autoescape=True),
            PurchaseSource.supplier_name.contains(search.strip(),autoescape=True)))
    return [{"id":p.id,"order_no":p.platform_order_no,"platform_code":p.platform_code,
        "supplier_name":p.supplier_name,"paid_amount":str(p.paid_amount) if p.paid_amount is not None else None}
        for p in db.scalars(q.order_by(PurchaseSource.id.desc()).limit(80)).all()]


class CoffeeSupplierRule(BaseModel):
    entity_id: int
    business_line_id: int
    supplier: str = Field(min_length=1, max_length=255)
    enabled: bool


def _supplier_key(entity_id, supplier):
    from hashlib import sha256
    return sha256(f"{entity_id}:{supplier.strip()}".encode()).hexdigest()


def _supplier_rules(db, keys):
    # The latest explicit enable/disable event is authoritative across workers.
    from app.modules.foundation.models import AuditLog
    events = db.execute(select(AuditLog.resource_id, AuditLog.after_snapshot).where(
        AuditLog.resource_type == "coffee_supplier_rule", AuditLog.resource_id.in_(keys),
        AuditLog.action == "coffee.supplier_rule.set").order_by(AuditLog.id))
    return {key: event for key, event in events}


@router.get("/project/coffee-supplier-rule")
def supplier_rule(entity_id: int, business_line_id: int, supplier: str,
                  db: Session = Depends(get_db), u: CurrentUser = Depends(require_roles(*FINANCE))):
    check_scope(db, u, entity_id, business_line_id, True)
    key = _supplier_key(entity_id, supplier)
    rule = _supplier_rules(db, [key]).get(key, {})
    return {"enabled": bool(rule.get("enabled") and rule.get("business_line_id") == business_line_id)}


@router.put("/project/coffee-supplier-rule")
def set_supplier_rule(p: CoffeeSupplierRule, db: Session = Depends(get_db),
                      u: CurrentUser = Depends(require_roles(*FINANCE))):
    check_scope(db, u, p.entity_id, p.business_line_id, True)
    p.supplier = p.supplier.strip()
    if not p.supplier or active_line(db, p.business_line_id).code != "coffee":
        fail("INVALID_RULE", "请选择咖啡项目和完整供应商名称", 422)
    key = _supplier_key(p.entity_id, p.supplier)
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended("coffee-rule:" + key, 0))))
    previous = _supplier_rules(db, [key]).get(key)
    if previous != p.model_dump():
        write_audit_log(db, actor_user_id=u.id, actor_username=u.username,
            action="coffee.supplier_rule.set", resource_type="coffee_supplier_rule", resource_id=key,
            before_snapshot=previous, after_snapshot=p.model_dump(), ip_address=u.ip_address)
    db.commit()
    return {"enabled": p.enabled}


def apply_supplier_rules(db, invoices, actor):
    from app.modules.ledger.archive_cutover import START, enabled
    eligible = [i for i in invoices if i.direction == "input" and not i.is_red and i.tax_status != "void"
                and i.currency_code == "CNY" and i.total_amount > 0 and i.counterparty_name
                and not i.business_line_id and not i.project_id and not i.journal_entry_id]
    if not eligible:
        return
    rules = _supplier_rules(db, {_supplier_key(i.entity_id, i.counterparty_name) for i in eligible})
    for inv in eligible:
        rule = rules.get(_supplier_key(inv.entity_id, inv.counterparty_name))
        if not rule or not rule["enabled"] or rule["supplier"] != inv.counterparty_name.strip():
            continue
        line = db.get(BusinessLine, rule["business_line_id"])
        if not line or not line.is_active or line.code != "coffee":
            continue
        if inv.period_ym < START and enabled(db, inv.entity_id):
            continue
        if allocations(db, inv.id) or version(db, inv.id):
            continue
        try:
            with db.begin_nested():
                replace_allocations(db, inv, Assign(version=0, reason="供应商自动归属：" + rule["supplier"],
                    splits=[Split(business_line_id=line.id, net=inv.amount_excl_tax, tax=inv.tax_amount)]),
                    actor, match_purchase=False)
        except AppError as err:
            audit(db, actor, "invoice.supplier_rule_skip", inv.id, {}, {"reason": err.code})


class CoffeePurchaseClaim(BaseModel):
    assign_invoice_id: int | None = Field(default=None, gt=0)
    assignment_version: int | None = Field(default=None, ge=0)
    entity_id:int
    business_line_id:int
    allocation_id:int
    purchase_source_id:int
    goods_receipt_id:int|None=None
    amount:str=Field(min_length=1,max_length=40)
    reason:str=Field(min_length=1,max_length=500)
    amount_mode: Literal["set", "add"] = "set"


class CoffeePurchaseClaimBatchItem(BaseModel):
    assign_invoice_id: int | None = Field(default=None, gt=0)
    assignment_version: int | None = Field(default=None, ge=0)
    allocation_id: int = Field(ge=0)
    purchase_source_id: int = Field(gt=0)
    goods_receipt_id: int | None = None
    amount: str = Field(min_length=1, max_length=40)
    reason: str = Field(min_length=1, max_length=500)
    amount_mode: Literal["set", "add"] = "add"


class CoffeePurchaseRepriceLineOverride(BaseModel):
    line_id: int = Field(gt=0)
    amount: Decimal = Field(ge=0, max_digits=18, decimal_places=2)

    @field_validator("amount", mode="before")
    @classmethod
    def strict_override_amount(cls, v):
        from .rules import amount
        if isinstance(v, (float, bool)):
            raise ValueError("金额必须以十进制字符串传输")
        return amount(v)


class CoffeePurchaseRepriceBatchItem(BaseModel):
    purchase_source_id: int = Field(gt=0)
    expected_purchase_amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    expected_invoice_amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    line_overrides: list[CoffeePurchaseRepriceLineOverride] | None = None

    @field_validator("expected_purchase_amount", "expected_invoice_amount", mode="before")
    @classmethod
    def strict_reprice_amount(cls, v):
        from .rules import amount
        if isinstance(v, (float, bool)):
            raise ValueError("金额必须以十进制字符串传输")
        return amount(v)


class CoffeePurchaseClaimBatchRequest(BaseModel):
    entity_id: int = Field(gt=0)
    business_line_id: int = Field(gt=0)
    claims: list[CoffeePurchaseClaimBatchItem] = Field(min_length=1, max_length=200)
    reprices: list[CoffeePurchaseRepriceBatchItem] = Field(default_factory=list, max_length=100)


@router.post("/project/coffee-purchase-claims")
def claim_coffee_purchase(p:CoffeePurchaseClaim,db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    check_coffee_claim_scope(db,u,p.entity_id,p.business_line_id,True)
    if not p.reason.strip():fail("REASON","请填写领取原因",422)
    if p.assign_invoice_id:
        if not u.roles.intersection(FINANCE) or p.assignment_version is None or p.allocation_id != 0:
            fail("FORBIDDEN", "请由财务确认整票归属", 403)
        iid = p.assign_invoice_id
    else:
        iid = db.scalar(select(alloc.c.invoice_id).where(alloc.c.id == p.allocation_id))
        if not iid:
            fail("ALLOC_NOT_FOUND", "分配不存在", 404)
    lock_invoice_families(db, [iid])
    inv = db.scalar(select(Invoice).where(Invoice.id == iid).with_for_update().execution_options(populate_existing=True))
    if not inv or inv.entity_id != p.entity_id or inv.direction != "input":
        fail("SCOPE_MISMATCH", "请核对采购主体和发票方向", 409)
    if p.assign_invoice_id:
        if inv.is_red or inv.tax_status == "void" or inv.currency_code != "CNY":
            fail("INVALID_INVOICE", "仅有效人民币蓝票可分配到采购单")
        if version(db, iid) != p.assignment_version:
            fail("STALE_VERSION", "归属已变化，请刷新核对")
        old = allocations(db, iid)
        if len(old) > 1 or any(x["business_line_id"] == p.business_line_id for x in old):
            fail("ALREADY_ALLOCATED", "已归属咖啡或存在多项目分摊，请刷新核对")
        replace_allocations(db, inv, Assign(version=p.assignment_version, reason=p.reason,
            splits=[Split(business_line_id=p.business_line_id, net=inv.amount_excl_tax, tax=inv.tax_amount)]),
            u, match_purchase=False, manual=True)
        allocation_id = db.scalar(select(alloc.c.id).where(alloc.c.invoice_id == iid,
            alloc.c.business_line_id == p.business_line_id, alloc.c.active.is_(True)))
    else:
        allocation_id = p.allocation_id
    a=db.execute(select(alloc).where(alloc.c.id==allocation_id,alloc.c.active.is_(True)).with_for_update()).mappings().first()
    if not a or a["business_line_id"]!=p.business_line_id or inv.entity_id!=p.entity_id or inv.direction!="input":
        fail("SCOPE_MISMATCH","取得发票未分配到该咖啡经营主体",409)
    from app.modules.coffee.models import PurchaseSource, GoodsReceipt
    from app.modules.coffee.finance_recon_service import create_manual_finance_link
    from app.modules.coffee.schemas import FinanceLinkCreateRequest
    has_receipt = select(GoodsReceipt.id).where(
        GoodsReceipt.purchase_source_id == PurchaseSource.id,
        GoodsReceipt.entity_id == p.entity_id,
        GoodsReceipt.po_id.is_(None),
        GoodsReceipt.status.in_(("draft", "posted")),
    ).exists()
    source = db.scalar(
        select(PurchaseSource).where(
            PurchaseSource.id == p.purchase_source_id,
            PurchaseSource.entity_id == p.entity_id,
            has_receipt,
        ).with_for_update()
    )
    if not source:
        fail("PURCHASE_SOURCE_INVALID","请选择当前主体草稿或已入库的直接采购订单",422)
    try:
        req=FinanceLinkCreateRequest(link_kind="invoice",target_id=inv.id,goods_receipt_id=p.goods_receipt_id,linked_amount=p.amount,
                                     match_basis=p.reason.strip())
    except (ValueError, AppError):
        fail("INVALID_AMOUNT","请输入有效的正数含税领取金额，精确到分",422)
    source_id = source.id
    order_no = source.platform_order_no
    rec=create_manual_finance_link(db,source,req,u,project_claim=True,scope_verified=True,locked_invoice=inv,
                                   source_locked=True,amount_mode=p.amount_mode)
    return {"ok":True,"link_id":rec.id,"allocation_id":allocation_id,"source_id":source_id,
            "order_no":order_no,"amount":rec.linked_amount}


@router.post("/project/coffee-purchase-claims/batch")
def claim_coffee_purchase_batch(
    p: CoffeePurchaseClaimBatchRequest,
    db: Session = Depends(get_db),
    u: CurrentUser = Depends(get_current_user),
):
    """Atomically assign invoices, link claims to purchase sources, and optionally reprice costs in one transaction."""
    check_coffee_claim_scope(db, u, p.entity_id, p.business_line_id, True)
    from app.modules.coffee import cost_correction
    from app.modules.coffee.finance_recon_service import create_manual_finance_link
    from app.modules.coffee.models import GoodsReceipt, PurchaseSource
    from app.modules.coffee.schemas import (
        FinanceLinkCreateRequest,
        PurchaseCostCorrectionRequest,
        PurchaseCostLineOverride,
    )

    try:
        resolved_iids: list[int] = []
        alloc_ids_to_lookup = sorted({item.allocation_id for item in p.claims if not item.assign_invoice_id})
        alloc_to_inv: dict[int, int] = {}
        if alloc_ids_to_lookup:
            for aid, iid in db.execute(
                select(alloc.c.id, alloc.c.invoice_id).where(alloc.c.id.in_(alloc_ids_to_lookup))
            ).all():
                alloc_to_inv[int(aid)] = int(iid)

        for item in p.claims:
            if not item.reason.strip():
                fail("REASON", "请填写领取原因", 422)
            if item.assign_invoice_id:
                if not u.roles.intersection(FINANCE) or item.assignment_version is None or item.allocation_id != 0:
                    fail("FORBIDDEN", "请由财务确认整票归属", 403)
                resolved_iids.append(item.assign_invoice_id)
            else:
                iid = alloc_to_inv.get(item.allocation_id)
                if not iid:
                    fail("ALLOC_NOT_FOUND", "分配不存在", 404)
                resolved_iids.append(iid)

        unique_iids = sorted(set(resolved_iids))
        # Global lock order: invoice families -> invoices -> purchase sources -> receipts/warehouses.
        lock_invoice_families(db, unique_iids)
        inv_map = {
            inv_obj.id: inv_obj
            for inv_obj in db.scalars(
                select(Invoice)
                .where(Invoice.id.in_(unique_iids))
                .order_by(Invoice.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            ).all()
        }
        for iid in unique_iids:
            inv_obj = inv_map.get(iid)
            if not inv_obj or inv_obj.entity_id != p.entity_id or inv_obj.direction != "input":
                fail("SCOPE_MISMATCH", "请核对采购主体和发票方向", 409)

        assigned_allocs: dict[int, int] = {}
        for item in p.claims:
            if not item.assign_invoice_id or item.assign_invoice_id in assigned_allocs:
                continue
            iid = item.assign_invoice_id
            inv_obj = inv_map[iid]
            if inv_obj.is_red or inv_obj.tax_status == "void" or inv_obj.currency_code != "CNY":
                fail("INVALID_INVOICE", "仅有效人民币蓝票可分配到采购单")
            if version(db, iid) != item.assignment_version:
                fail("STALE_VERSION", "归属已变化，请刷新核对")
            old = allocations(db, iid)
            if len(old) > 1 or any(x["business_line_id"] == p.business_line_id for x in old):
                fail("ALREADY_ALLOCATED", "已归属咖啡或存在多项目分摊，请刷新核对")
            replace_allocations(
                db,
                inv_obj,
                Assign(
                    version=item.assignment_version,
                    reason=item.reason,
                    splits=[Split(business_line_id=p.business_line_id, net=inv_obj.amount_excl_tax, tax=inv_obj.tax_amount)],
                ),
                u,
                match_purchase=False,
                manual=True,
            )
            new_aid = db.scalar(
                select(alloc.c.id).where(
                    alloc.c.invoice_id == iid,
                    alloc.c.business_line_id == p.business_line_id,
                    alloc.c.active.is_(True),
                )
            )
            if not new_aid:
                fail("ALLOC_NOT_FOUND", "分配创建失败", 409)
            assigned_allocs[iid] = int(new_aid)

        all_source_ids = sorted(
            {item.purchase_source_id for item in p.claims} | {r.purchase_source_id for r in p.reprices}
        )
        has_receipt = select(GoodsReceipt.id).where(
            GoodsReceipt.purchase_source_id == PurchaseSource.id,
            GoodsReceipt.entity_id == p.entity_id,
            GoodsReceipt.po_id.is_(None),
            GoodsReceipt.status.in_(("draft", "posted")),
        ).exists()
        source_map = {
            src_obj.id: src_obj
            for src_obj in db.scalars(
                select(PurchaseSource)
                .where(
                    PurchaseSource.id.in_(all_source_ids),
                    PurchaseSource.entity_id == p.entity_id,
                    has_receipt,
                )
                .order_by(PurchaseSource.id)
                .with_for_update()
            ).all()
        }
        if len(source_map) != len(all_source_ids):
            fail("PURCHASE_SOURCE_INVALID", "请选择当前主体草稿或已入库的直接采购订单", 422)

        claim_results = []
        for item, iid in zip(p.claims, resolved_iids):
            inv_obj = inv_map[iid]
            allocation_id = assigned_allocs[iid] if item.assign_invoice_id else item.allocation_id
            a_row = db.execute(
                select(alloc).where(alloc.c.id == allocation_id, alloc.c.active.is_(True)).with_for_update()
            ).mappings().first()
            if not a_row or a_row["business_line_id"] != p.business_line_id or a_row["invoice_id"] != iid:
                fail("SCOPE_MISMATCH", "取得发票未分配到该咖啡经营主体", 409)
            try:
                req = FinanceLinkCreateRequest(
                    link_kind="invoice",
                    target_id=inv_obj.id,
                    goods_receipt_id=item.goods_receipt_id,
                    linked_amount=item.amount,
                    match_basis=item.reason.strip(),
                )
            except (ValueError, AppError):
                fail("INVALID_AMOUNT", "请输入有效的正数含税领取金额，精确到分", 422)
            src_obj = source_map[item.purchase_source_id]
            rec = create_manual_finance_link(
                db,
                src_obj,
                req,
                u,
                project_claim=True,
                commit=False,
                scope_verified=True,
                locked_invoice=inv_obj,
                source_locked=True,
                amount_mode=item.amount_mode,
            )
            claim_results.append({
                "link_id": rec.id,
                "allocation_id": allocation_id,
                "invoice_id": inv_obj.id,
                "invoice_no": inv_obj.invoice_no,
                "source_id": src_obj.id,
                "order_no": src_obj.platform_order_no,
                "amount": rec.linked_amount,
            })

        reprice_results = []
        seen_reprice_sources: set[int] = set()
        for rp in sorted(p.reprices, key=lambda x: x.purchase_source_id):
            if rp.purchase_source_id in seen_reprice_sources:
                fail("DUPLICATE_REPRICE_SOURCE", "同一采购订单不能重复提交成本修正", 422)
            seen_reprice_sources.add(rp.purchase_source_id)
            overrides = (
                [PurchaseCostLineOverride(line_id=ov.line_id, amount=ov.amount) for ov in rp.line_overrides]
                if rp.line_overrides is not None
                else None
            )
            corr_payload = PurchaseCostCorrectionRequest(
                expected_purchase_amount=rp.expected_purchase_amount,
                expected_invoice_amount=rp.expected_invoice_amount,
                line_overrides=overrides,
            )
            _, meta = cost_correction.correct_purchase_cost(
                db,
                rp.purchase_source_id,
                corr_payload,
                u,
                commit=False,
                scope_verified=True,
                return_meta=True,
            )
            reprice_results.append(meta)

        db.commit()
        return {"ok": True, "claims": claim_results, "repriced": reprice_results}
    except Exception:
        db.rollback()
        raise


@router.get("/project/targets")
def list_targets(entity_id:int,business_line_id:int,db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    check_scope(db,u,entity_id,business_line_id)
    result=rows(db,select(targets).where(targets.c.entity_id==entity_id,targets.c.business_line_id==business_line_id,targets.c.active.is_(True)).order_by(targets.c.code))
    if active_line(db,business_line_id).code=="exhibition" and result:
        from app.modules.projects.models import ExhibitionCostTarget, ExhibitionProject, ExhibitionProjectSession, ExhibitionTargetLink
        all_ids=[t["id"] for t in result]
        cost_target_ids=set(db.execute(select(ExhibitionCostTarget.target_id).where(ExhibitionCostTarget.target_id.in_(all_ids))).scalars().all())
        result=[t for t in result if t["id"] not in cost_target_ids]
        # Include the meeting address in invoice-claim choices so similarly named
        # meetings can be distinguished without changing the underlying target.
        def place_text(*values):
            distinct=[]
            for value in values:
                text=str(value or "").strip()
                if text and text not in distinct:
                    distinct.append(text)
            return " · ".join(distinct)
        remaining_ids=[t["id"] for t in result]
        proj_by_target={}
        if remaining_ids:
            for tid,proj in db.execute(select(ExhibitionTargetLink.target_id,ExhibitionProject).join(
                ExhibitionTargetLink,ExhibitionTargetLink.project_id==ExhibitionProject.id
            ).where(ExhibitionTargetLink.target_id.in_(remaining_ids))).all():
                proj_by_target[tid]=proj
        sessions_by_proj:dict[int,list]={}
        proj_ids=[p.id for p in proj_by_target.values()]
        if proj_ids:
            for sess in db.execute(select(ExhibitionProjectSession).where(
                ExhibitionProjectSession.project_id.in_(proj_ids)
            ).order_by(ExhibitionProjectSession.session_on)).scalars().all():
                sessions_by_proj.setdefault(sess.project_id,[]).append(sess)
        for t in result:
            project=proj_by_target.get(t["id"])
            addresses=[]
            if project:
                base_address=place_text(project.city,project.venue)
                if base_address: addresses.append(base_address)
                for session in sessions_by_proj.get(project.id,[]):
                    address=place_text(session.city,session.venue)
                    if address and address not in addresses: addresses.append(address)
            t["meeting_address"]=" / ".join(addresses)
    # Meeting archive totals come from claimed allocations only; no ledger side effects.
    if result:
        target_ids=[t["id"] for t in result]
        agg_map={
            row[0]:(int(row[1]),str(row[2]),str(row[3]))
            for row in db.execute(
                select(classify.c.target_id,func.count(classify.c.id),func.coalesce(func.sum(classify.c.net),0),func.coalesce(func.sum(classify.c.tax),0))
                .where(classify.c.target_id.in_(target_ids),classify.c.active.is_(True))
                .group_by(classify.c.target_id)
            ).all()
        }
        for t in result:
            cnt,net,tax=agg_map.get(t["id"],(0,"0","0"))
            t["claimed_count"]=cnt; t["claimed_net"]=net; t["claimed_tax"]=tax
    return result

@router.post("/project/targets",status_code=201)
def create_target(p:Target,db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    check_scope(db,u,p.entity_id,p.business_line_id,True)
    if not db.get(Entity,p.entity_id):fail("ENTITY","主体不存在",404)
    if active_line(db,p.business_line_id).code=="exhibition":
        if p.code.strip().upper().startswith("EX-COST-"):fail("RESERVED_CODE","该编号为系统费用归属保留编号",422)
        if p.kind!="meeting":
            fail("EXHIBITION_REAL_PROJECT_REQUIRED","会务合同只能在真实会议项目内建立，不能成为独立发票领取目标",422)
        from app.modules.projects.router import create_project, ProjectIn
        result=create_project(ProjectIn(entity_id=p.entity_id, project_no=p.code, name=p.name,project_type="meeting"),db,u)
        return dict(db.execute(select(targets).where(targets.c.id==result["target_id"])).mappings().one())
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
    inv=invoice(db,a["invoice_id"],True,check_archive=False)
    check_scope(db,u,inv.entity_id,a["business_line_id"],True)
    guard(db,inv,p.version,check_period_open=not _is_archived_invoice(db,inv),manual_metadata=True)
    a=db.execute(select(alloc).where(alloc.c.id==allocation_id,alloc.c.active.is_(True))).mappings().first()
    if not a:fail("REVOKED","分配已撤回")
    if inv.direction!="input" and active_line(db,a["business_line_id"]).code!="exhibition": fail("NOT_INPUT_INVOICE","开具发票不进入该业务领取池",422)
    if not p.reason.strip(): fail("REASON","请填写变更原因",422)
    if len(p.splits)>1: fail("SPLIT_NOT_SUPPORTED","一笔分配只能领取到一个项目",422)
    if not p.splits:
        return release_claim(allocation_id,Release(entity_id=inv.entity_id,business_line_id=a["business_line_id"],reason=p.reason),db,u)
    x=p.splits[0]
    if x.net!=a["net"] or x.tax!=a["tax"]:
        fail("WHOLE_ALLOCATION_REQUIRED","必须完整领取本笔分配金额",422)
    claim_batch(Claim(entity_id=inv.entity_id,business_line_id=a["business_line_id"],
        target_id=x.target_id,allocation_ids=[allocation_id],reason=p.reason),db,u)
    result=allocation_view(db,dict(a)); result["version"]=version(db,inv.id)
    return result


class Claim(BaseModel):
    entity_id: int
    business_line_id: int
    target_id: int
    allocation_ids: list[int] = Field(min_length=1,max_length=200)
    reason: str = Field(min_length=1,max_length=500)


@router.post("/project/claims")
def claim_batch(p:Claim,db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    return claim_batch_impl(p,db,u)


def claim_batch_impl(p:Claim,db:Session,u:CurrentUser,*,cost_claim=False,commit=True):
    """Project claims N pool invoices into one destination in a single transaction.

    A claimed invoice can never be claimed again by another meeting: rule 4 of the
    design (one invoice, one archive). Re-claiming to the same meeting is a no-op.
    """
    check_scope(db,u,p.entity_id,p.business_line_id,True)
    tgt=db.execute(select(targets).where(targets.c.id==p.target_id,targets.c.entity_id==p.entity_id,
        targets.c.business_line_id==p.business_line_id,targets.c.active.is_(True))).mappings().first()
    if not tgt: fail("TARGET_SCOPE","领取目标不属于该项目或主体",422)
    line=active_line(db,p.business_line_id)
    if line.code=="shared": fail("SHARED","公司公共不需要项目领取",422)
    if line.code=="coffee": fail("COFFEE_PURCHASE_REQUIRED","咖啡取得发票请在收件箱选择实际采购订单领取",422)
    if not p.reason.strip(): fail("REASON","请填写领取原因",422)

    ids=list(dict.fromkeys(p.allocation_ids))
    # Match finance allocation lock order: invoice first, then allocation.
    invoice_ids=db.execute(select(alloc.c.invoice_id).where(alloc.c.id.in_(ids)).distinct()).scalars().all()
    lock_invoice_families(db,invoice_ids)
    for iid in sorted(invoice_ids): invoice(db,iid,True)
    meeting_target=False
    if line.code=="exhibition":
        from app.modules.projects.models import ExhibitionTargetLink, ExhibitionProject
        from app.modules.projects.router import ensure_edit
        from app.modules.projects.cost_claims import check_target_access
        cost=check_target_access(db,u,p.target_id)
        if cost:
            if not cost_claim:fail("USE_COST_CLAIM","团队/个人发票须通过费用档案领取并登记付款用途",422)
        else:
            if cost_claim:fail("COST_TARGET_INVALID","非团队/个人费用归属",422)
            link=db.execute(select(ExhibitionTargetLink).where(ExhibitionTargetLink.target_id==p.target_id,ExhibitionTargetLink.contract_id.is_(None))).scalar_one_or_none()
            if not link:fail("LEGACY_TARGET","旧目标尚未绑定真实会务项目，请先人工核验",409)
            project=db.execute(select(ExhibitionProject).where(ExhibitionProject.id==link.project_id).with_for_update()).scalar_one()
            ensure_edit(db,u,project,"invoice")
            meeting_target=True
            if project.status in {"archived","settled","cancelled"}:
                fail("PROJECT_CLOSED","已结清、归档或取消的项目不能领取发票")
    locked=rows(db,select(alloc).where(alloc.c.id.in_(ids),alloc.c.active.is_(True)).order_by(alloc.c.id).with_for_update())
    found={a["id"] for a in locked}
    missing=[i for i in ids if i not in found]
    if missing: fail("ALLOC_NOT_FOUND","以下分配不存在或已撤回："+",".join(map(str,missing)),404)

    claimed=[]; skipped=0
    for a in locked:
        inv=invoice(db,a["invoice_id"],True,check_archive=False)
        if inv.entity_id!=p.entity_id or a["business_line_id"]!=p.business_line_id:
            fail("SCOPE_MISMATCH","发票 "+inv.invoice_no+" 不属于该主体和业务线",409)
        if inv.direction!="input" and not meeting_target:
            fail("NOT_INPUT_INVOICE","开具发票只能归入具体会务会议，不进入团队或个人费用池",422)
        if inv.is_red:
            if inv.original_invoice_id is None:
                fail("RED_NOT_LINKED","红票 "+inv.invoice_no+" 尚未关联原蓝票，不能领取",422)
            origin=blue_claim(db,inv,a["business_line_id"])
            if not origin or p.target_id!=origin["target_id"]:
                fail("RED_INHERIT_MISMATCH","红票 "+inv.invoice_no+" 须跟随原蓝票的领取项目，不能领取到其他会议",409)
            validate_red_claim(db,inv,a,origin)
        existing=classifications(db,a["id"])
        if existing:
            if all(x["target_id"]==p.target_id for x in existing):
                skipped+=1; continue
            fail("ALREADY_CLAIMED","发票 "+inv.invoice_no+" 已被其他归属领取，不能重复领取",409)
        guard(db,inv,version(db,inv.id),allow_unopened=meeting_target,check_period_open=not _is_archived_invoice(db,inv),manual_metadata=True)
        guard_reimbursement(db,inv)
        if not (a["net"] or 0) and not (a["tax"] or 0):
            fail("ZERO","发票 "+inv.invoice_no+" 分配金额为零，无法领取",422)
        claim_id=db.execute(insert(classify).values(allocation_id=a["id"],target_id=p.target_id,
            net=a["net"],tax=a["tax"],reason=p.reason,created_by=u.id).returning(classify.c.id)).scalar_one()
        bumped=version(db,inv.id); bump(db,inv.id,bumped)
        audit(db,u,"invoice.claim",inv.id,{"target_id":None},
            {"target_id":p.target_id,"target_code":tgt["code"],"allocation_id":a["id"],
             "net":str(a["net"]),"tax":str(a["tax"]),"reason":p.reason})
        claimed.append({"invoice_no":inv.invoice_no,"allocation_id":a["id"],"net":str(a["net"]),"tax":str(a["tax"]),"claim_id":claim_id,"is_red":inv.is_red})
    if commit:db.commit()
    return {"target":{"id":tgt["id"],"code":tgt["code"],"name":tgt["name"]},"claimed":len(claimed),
        "skipped":skipped,"invoices":claimed,
        "claimed_net":str(sum((Decimal(x["net"]) for x in claimed),Decimal("0"))),
        "claimed_tax":str(sum((Decimal(x["tax"]) for x in claimed),Decimal("0")))}


class ContractClaim(Claim):
    contract_id: int | None = None
    account_id: int = Field(gt=0)
    reason: str = Field(default="会务项目发票领取", min_length=1, max_length=500)
    payer_type: Literal["company", "project_fund", "employee", "other"] = "company"
    payer_user_id: int | None = Field(default=None, gt=0)
    reimbursement_intent: Literal["none", "pending", "self_paid"] = "none"


def meeting_for_target(db, user, target_id: int, entity_id: int, business_line_id: int):
    from app.modules.projects.models import ExhibitionProject, ExhibitionTargetLink
    from app.modules.projects.router import ensure_view
    check_scope(db, user, entity_id, business_line_id)
    if active_line(db, business_line_id).code != "exhibition":
        fail("TARGET_SCOPE", "只能选择会务项目合同", 422)
    project = db.execute(select(ExhibitionProject).join(ExhibitionTargetLink,
        ExhibitionTargetLink.project_id == ExhibitionProject.id).where(
        ExhibitionTargetLink.target_id == target_id, ExhibitionTargetLink.contract_id.is_(None),
        ExhibitionProject.entity_id == entity_id, ExhibitionProject.business_line_id == business_line_id)).scalar_one_or_none()
    if not project:
        fail("TARGET_SCOPE", "会议不属于当前经营主体或业务线", 404)
    ensure_view(db, user, project)
    return project


@router.get("/project/targets/{target_id}/contracts")
def target_contracts(target_id: int, entity_id: int, business_line_id: int, direction: str = Query(pattern="^(input|output)$"),
        db: Session = Depends(get_db), u: CurrentUser = Depends(get_current_user)):
    from app.modules.projects.models import ExhibitionContract
    project = meeting_for_target(db, u, target_id, entity_id, business_line_id)
    contract_direction = "expense" if direction == "input" else "income"
    contracts = db.execute(select(ExhibitionContract).where(ExhibitionContract.project_id == project.id,
        ExhibitionContract.direction == contract_direction).order_by(ExhibitionContract.id)).scalars().all()
    return [{"id": c.id, "contract_no": c.contract_no, "name": c.name, "status": c.status} for c in contracts]


@router.get("/project/targets/{target_id}/expense-payers")
def target_expense_payers(target_id: int, entity_id: int, business_line_id: int,
        db: Session = Depends(get_db), u: CurrentUser = Depends(get_current_user)):
    from app.modules.projects.router import ensure_edit, expense_payers
    project = meeting_for_target(db, u, target_id, entity_id, business_line_id)
    ensure_edit(db, u, project, "invoice")
    return [{"id": person.id, "name": person.display_name} for person in
            expense_payers(db, u, project.entity_id, project.business_line_id, project.id)]


class DeskAssignment(BaseModel):
    version: int = Field(ge=0)
    business_line_id: int = Field(gt=0)
    account_id: int = Field(gt=0)
    target_id: int | None = Field(default=None, gt=0)
    payer_type: Literal["company", "employee"] = "company"
    payer_user_id: int | None = Field(default=None, gt=0)
    reimbursement_intent: Literal["none", "pending", "self_paid"] = "none"


@router.get("/finance/invoices/{invoice_id}/meetings")
def desk_meetings(invoice_id: int, business_line_id: int, db: Session = Depends(get_db),
                  u: CurrentUser = Depends(require_roles(*FINANCE))):
    from app.modules.projects.models import ExhibitionProject, ExhibitionProjectSession, ExhibitionTargetLink
    from app.modules.projects.router import ensure_edit
    inv = invoice(db, invoice_id)
    check_scope(db, u, inv.entity_id, business_line_id, True)
    if active_line(db, business_line_id).code != "exhibition":
        fail("TARGET_SCOPE", "请选择会务业务", 422)
    query = (select(ExhibitionProject, targets.c.id)
        .join_from(ExhibitionProject, ExhibitionTargetLink, ExhibitionTargetLink.project_id == ExhibitionProject.id)
        .join(targets, targets.c.id == ExhibitionTargetLink.target_id)
        .where(ExhibitionTargetLink.contract_id.is_(None), targets.c.active.is_(True),
               targets.c.entity_id == inv.entity_id, targets.c.business_line_id == business_line_id,
               ExhibitionProject.entity_id == inv.entity_id, ExhibitionProject.business_line_id == business_line_id,
               ExhibitionProject.status.notin_(["archived","settled","cancelled"]))
        .order_by(ExhibitionProject.id.desc()))
    options = []
    eligible = list(db.execute(query))
    project_ids = [project.id for project, _ in eligible]
    sessions = {}
    if project_ids:
        for session in db.scalars(select(ExhibitionProjectSession).where(
                ExhibitionProjectSession.project_id.in_(project_ids)).order_by(ExhibitionProjectSession.id)):
            sessions.setdefault(session.project_id, []).append(session)
    def place(city, venue):
        parts = list(dict.fromkeys(str(x or "").strip() for x in (city, venue) if str(x or "").strip()))
        return " · ".join(parts)
    for project, target_id in eligible:
        try:
            ensure_edit(db, u, project, "invoice")
        except AppError as exc:
            if exc.status_code != 403:
                raise
            continue
        places = list(dict.fromkeys(x for x in [
            place(project.city, project.venue),
            *(place(row.city, row.venue) for row in sessions.get(project.id, []))
        ] if x))
        address = " / ".join(places)
        options.append({"value":target_id, "label":f"{project.project_no} · {project.name} · {address or '地点未填写'}", "address":address})
    return options


@router.put("/finance/invoices/{invoice_id}/assignment")
def save_desk_assignment(invoice_id: int, p: DeskAssignment, db: Session = Depends(get_db),
                         u: CurrentUser = Depends(require_roles(*FINANCE))):
    from app.modules.projects.router import InvoiceLinkIn, link_project_invoice_impl
    from app.modules.projects.models import ExhibitionInvoiceLink
    from app.modules.treasury.account_choices import save_choices
    inv = invoice(db, invoice_id, True)
    guard(db, inv, p.version)
    guard_reimbursement(db, inv)
    if inv.direction != "input" or inv.is_red:
        fail("INVALID_INPUT", "仅支持正常取得发票", 422)
    meeting = active_line(db, p.business_line_id).code == "exhibition"
    if meeting != (p.target_id is not None):
        fail("TARGET_SCOPE", "请核对业务和具体会议", 422)
    assign_whole_invoice(db, inv, p.business_line_id, u)
    if meeting:
        project = meeting_for_target(db, u, p.target_id, inv.entity_id, p.business_line_id)
        if project.status in {"archived","settled","cancelled"}:
            fail("PROJECT_CLOSED", "会议已关闭")
        part, = allocations(db, inv.id)
        prior = classifications(db, part["id"])
        if prior:
            if len(prior) != 1 or prior[0]["target_id"] != p.target_id:
                fail("CLAIM_CONFLICT", "原认领与所选项目不一致，请核对原认领")
            claim_id = prior[0]["id"]
            link = db.scalar(select(ExhibitionInvoiceLink).where(
                ExhibitionInvoiceLink.claim_id == claim_id).with_for_update())
            if link and (link.contract_id or link.expense_id):
                fail("LINKED", "已有合同或支出明细，请从原单核对")
        else:
            result = claim_batch_impl(Claim(entity_id=inv.entity_id, business_line_id=p.business_line_id,
                allocation_ids=[part["id"]], target_id=p.target_id, reason="发票处理认领会议"), db, u, commit=False)
            if result["skipped"]:
                fail("STALE_VERSION", "认领已变化，请刷新")
            claim_id = result["invoices"][0]["claim_id"]
            link = None
        payer_supplied = bool({"payer_type", "payer_user_id", "reimbursement_intent"} & p.model_fields_set)
        link_payload = InvoiceLinkIn(account_id=p.account_id,
            note=link.note if link else "发票处理认领会议")
        if payer_supplied or p.payer_type != "company" or p.payer_user_id is not None or p.reimbursement_intent != "none":
            from app.modules.projects.router import expense_payment_intent, ensure_edit
            ensure_edit(db, u, project, "expense")
            intent = expense_payment_intent(db, u, project.entity_id, project.business_line_id, project.id,
                p.payer_type, p.payer_user_id, p.reimbursement_intent)
            link_payload = InvoiceLinkIn(account_id=p.account_id,
                note=link.note if link else "发票处理认领会议",
                payer_type=p.payer_type, payer_user_id=p.payer_user_id, reimbursement_intent=intent)
        link_project_invoice_impl(project.id, claim_id, link_payload, db, u, commit=False)
    if version(db, inv.id) == p.version:
        bump(db, inv.id, p.version)
    # save_choices performs the only commit, including the claim and both audit records.
    return save_choices(db, "invoice", [inv.id], p.account_id, u)


@router.post("/project/contract-claims")
def claim_to_contract(p: ContractClaim, db: Session = Depends(get_db), u: CurrentUser = Depends(get_current_user)):
    from app.modules.projects.router import InvoiceLinkIn, link_project_invoice_impl, expense_payment_intent, ensure_edit
    project = meeting_for_target(db, u, p.target_id, p.entity_id, p.business_line_id)
    intent = "none"
    if p.payer_type == "employee" or p.payer_user_id is not None or p.reimbursement_intent != "none":
        from app.modules.treasury.models import Invoice
        directions = db.execute(select(Invoice.direction).select_from(alloc).join(
            Invoice, Invoice.id == alloc.c.invoice_id).where(alloc.c.id.in_(p.allocation_ids))).scalars().all()
        if len(directions) != len(p.allocation_ids) or any(direction != "input" for direction in directions):
            fail("PAYER_ONLY_INPUT", "个人垫付及报销登记仅适用于取得发票", 422)
        ensure_edit(db, u, project, "expense")
        intent = expense_payment_intent(db, u, project.entity_id, project.business_line_id, project.id,
            p.payer_type, p.payer_user_id, p.reimbursement_intent)
    result = claim_batch_impl(p, db, u, commit=False)
    if result["skipped"]:
        fail("ALREADY_CLAIMED", "发票领取状态已变化，请刷新后重试", 409)
    for item in result["invoices"]:
        link_payload = InvoiceLinkIn(contract_id=p.contract_id, account_id=p.account_id, note=p.reason)
        if p.payer_type != "company" or p.payer_user_id is not None or intent != "none":
            link_payload = InvoiceLinkIn(contract_id=p.contract_id, account_id=p.account_id, note=p.reason,
                payer_type=p.payer_type, payer_user_id=p.payer_user_id, reimbursement_intent=intent)
        link_project_invoice_impl(project.id, item["claim_id"], link_payload, db, u, commit=False)
    db.commit()
    return result


class Release(BaseModel):
    entity_id: int
    business_line_id: int
    target_id: int | None = None
    reason: str = Field(min_length=1,max_length=500)


class ChangeClaimTarget(BaseModel):
    target_id: int = Field(gt=0)
    account_id: int = Field(gt=0)
    payer_type: Literal["company", "employee"] = "company"
    payer_user_id: int | None = Field(default=None, gt=0)
    reimbursement_intent: Literal["none", "pending", "self_paid"] = "none"
    reason: str = Field(default="从领取弹窗保存修改",max_length=500)


@router.post("/project/allocations/{allocation_id}/release")
def release_claim(allocation_id:int,p:Release,db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    """Return a claimed invoice to the business pool without deleting the claim record.

    Release only clears the business link: no ledger entry, no change to invoice
    amounts, tax status, evidence or certification.
    """
    a=db.execute(select(alloc).where(alloc.c.id==allocation_id)).mappings().first()
    if not a:fail("NOT_FOUND","分配不存在",404)
    inv=invoice(db,a["invoice_id"],True,check_archive=False)
    a=db.execute(select(alloc).where(alloc.c.id==allocation_id,alloc.c.active.is_(True)).with_for_update()).mappings().first()
    if not a:fail("NOT_FOUND","分配已撤回",404)
    guard(db,inv,version(db,inv.id),check_period_open=not _is_archived_invoice(db,inv),manual_metadata=True)
    guard_reimbursement(db,inv)
    if inv.entity_id!=p.entity_id or a["business_line_id"]!=p.business_line_id:
        fail("SCOPE_MISMATCH","该发票不属于当前主体和业务线",409)
    if not set(u.roles)&set(FINANCE):check_scope(db,u,inv.entity_id,a["business_line_id"],True)
    if not p.reason.strip():fail("REASON","请填写撤回原因",422)
    q=select(classify).where(classify.c.allocation_id==allocation_id,classify.c.active.is_(True))
    if p.target_id is not None:q=q.where(classify.c.target_id==p.target_id)
    old=rows(db,q.order_by(classify.c.id))
    if not old:fail("NOT_CLAIMED","该发票当前没有被领取，无需撤回",409)
    if active_line(db,p.business_line_id).code=="exhibition":
        from app.modules.projects.models import ExhibitionInvoiceLink
        if db.execute(select(ExhibitionInvoiceLink.id).where(
            ExhibitionInvoiceLink.claim_id.in_([r["id"] for r in old]),
            ExhibitionInvoiceLink.expense_id.is_not(None))).first():
            fail("EXPENSE_REFERENCE_IN_USE","该发票已关联支出明细，请先在支出明细解除关联")
        if db.execute(select(ExhibitionInvoiceLink.id).where(
            ExhibitionInvoiceLink.claim_id.in_([r["id"] for r in old]),
            ExhibitionInvoiceLink.contract_id.is_not(None))).first():
            fail("CONTRACT_REFERENCE_IN_USE","该发票已关联合同，请先在会议发票档案解除关联")
    if active_line(db,p.business_line_id).code=="exhibition":
        from app.modules.projects.cost_claims import check_target_access
        for c in old:check_target_access(db,u,c["target_id"])
    if active_line(db,p.business_line_id).code=="exhibition":
        from app.modules.projects.models import ExhibitionTargetLink, ExhibitionProject
        from app.modules.projects.router import ensure_edit
        for c in old:
            link=db.execute(select(ExhibitionTargetLink).where(ExhibitionTargetLink.target_id==c["target_id"])).scalar_one_or_none()
            if link:
                project=db.execute(select(ExhibitionProject).where(ExhibitionProject.id==link.project_id).with_for_update().execution_options(populate_existing=True)).scalar_one()
                if not set(u.roles)&set(FINANCE):ensure_edit(db,u,project,"invoice")
                if project.status in {"archived","settled","cancelled"}:
                    fail("PROJECT_CLOSED","已结清、归档或取消的项目须走财务调整")
    if not inv.is_red:
        linked=db.execute(select(classify.c.id).join(alloc,alloc.c.id==classify.c.allocation_id)
            .join(Invoice,Invoice.id==alloc.c.invoice_id).where(Invoice.original_invoice_id==inv.id,
            alloc.c.active.is_(True),classify.c.active.is_(True),alloc.c.business_line_id==a["business_line_id"])).first()
        if linked:fail("RED_CLAIM_EXISTS","存在关联红票领取，请先按红冲调整流程处理")
    db.execute(update(classify).where(classify.c.id.in_([r["id"] for r in old]))
        .values(active=False,released_at=func.now(),released_by=u.id,release_reason=p.reason))
    bump(db,inv.id,version(db,inv.id))
    audit(db,u,"invoice.project.release",allocation_id,{"claims":old},
        {"reason":p.reason,"target_id":p.target_id,"invoice_no":inv.invoice_no,
         "released_net":str(sum((r["net"] for r in old),Decimal("0"))),
         "released_tax":str(sum((r["tax"] for r in old),Decimal("0")))})
    result=allocation_view(db,dict(a));result["released"]=len(old);result["version"]=version(db,inv.id)
    db.commit()
    return result


@router.post("/project/claims/{claim_id}/target")
def change_claim_target(claim_id:int,p:ChangeClaimTarget,db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    """Move one whole active meeting claim while retaining its audit history."""
    from app.modules.projects.models import ExhibitionInvoiceLink, ExhibitionProject
    from app.modules.projects.router import ensure_edit, expense_payment_intent
    from app.modules.projects.cost_claims import check_target_access
    from app.modules.ledger.models import Account

    source=db.execute(select(classify.c.allocation_id).where(classify.c.id==claim_id,
        classify.c.active.is_(True))).scalar_one_or_none()
    if source is None:fail("CLAIM_NOT_FOUND","领取记录不存在或已撤回",404)
    initial=db.execute(select(alloc).where(alloc.c.id==source)).mappings().first()
    if not initial:fail("ALLOC_NOT_FOUND","发票分配不存在",404)
    inv=invoice(db,initial["invoice_id"],True,check_archive=False)
    lock_invoice_families(db,[inv.id])
    inv=invoice(db,inv.id,True,check_archive=False)
    allocation=db.execute(select(alloc).where(alloc.c.id==source,alloc.c.active.is_(True))
        .with_for_update()).mappings().first()
    claim=db.execute(select(classify).where(classify.c.id==claim_id,classify.c.active.is_(True))
        .with_for_update()).mappings().first()
    if not allocation or not claim:fail("CLAIM_CHANGED","发票领取状态已变化，请刷新后重试",409)
    if active_line(db,allocation["business_line_id"]).code!="exhibition":
        fail("CLAIM_TARGET_EDIT_UNSUPPORTED","仅会务项目发票支持直接修改领取项目",422)
    if not p.reason.strip():fail("REASON","修改说明不能为空",422)
    check_scope(db,u,inv.entity_id,allocation["business_line_id"],True)
    guard(db,inv,version(db,inv.id),check_period_open=not _is_archived_invoice(db,inv),manual_metadata=True)
    guard_reimbursement(db,inv)
    active_claims=classifications(db,allocation["id"])
    if len(active_claims)!=1 or active_claims[0]["id"]!=claim_id:
        fail("CLAIM_SPLIT_EXISTS","该发票存在多条有效领取归属，请先逐条核对后修改",409)
    old_project=meeting_for_target(db,u,claim["target_id"],inv.entity_id,allocation["business_line_id"])
    new_project=meeting_for_target(db,u,p.target_id,inv.entity_id,allocation["business_line_id"])
    ensure_edit(db,u,old_project,"invoice");ensure_edit(db,u,new_project,"invoice")
    if p.payer_type=="employee":
        ensure_edit(db,u,new_project,"expense")
    for project in {old_project.id:old_project,new_project.id:new_project}.values():
        project=db.execute(select(ExhibitionProject).where(ExhibitionProject.id==project.id)
            .with_for_update().execution_options(populate_existing=True)).scalar_one()
        if project.status in {"archived","settled","cancelled"}:
            fail("PROJECT_CLOSED","已结清、归档或取消的项目不能修改领取归属",409)
    check_target_access(db,u,claim["target_id"]);check_target_access(db,u,p.target_id)
    if inv.is_red:
        origin=blue_claim(db,inv,allocation["business_line_id"])
        if not origin or origin["target_id"]!=p.target_id:
            fail("RED_INHERIT_MISMATCH","红票必须跟随原蓝票的领取项目，不能修改到其他会议",409)
    else:
        linked_red=db.execute(select(classify.c.id).join(alloc,alloc.c.id==classify.c.allocation_id)
            .join(Invoice,Invoice.id==alloc.c.invoice_id).where(Invoice.original_invoice_id==inv.id,
                alloc.c.active.is_(True),classify.c.active.is_(True),
                alloc.c.business_line_id==allocation["business_line_id"])).first()
        if linked_red:fail("RED_CLAIM_EXISTS","存在关联红票领取，请先按红冲调整流程处理",409)

    old_link=db.execute(select(ExhibitionInvoiceLink).where(
        ExhibitionInvoiceLink.claim_id==claim_id,ExhibitionInvoiceLink.project_id==old_project.id)
        .with_for_update()).scalar_one_or_none()
    moving=claim["target_id"]!=p.target_id
    if old_link and moving and (old_link.contract_id is not None or old_link.expense_id is not None):
        fail("CLAIM_LINK_IN_USE","该发票已关联合同或费用，请先解除关联再修改领取项目",409)
    if old_link and not moving and old_link.expense_id is not None:
        fail("EXPENSE_REFERENCE_IN_USE","该发票已归入项目费用，请在费用记录中调整付款人和报销状态",409)
    account=db.get(Account,p.account_id)
    allowed_categories={"revenue"} if inv.direction=="output" else {"cost","expense"}
    if not account or not account.is_active or account.category not in allowed_categories:
        fail("INVOICE_ACCOUNT_INVALID","所选科目不存在、已停用或与发票方向不匹配",422)
    if db.execute(select(Account.id).where(Account.parent_code==account.code).limit(1)).first():
        fail("INVOICE_ACCOUNT_NOT_POSTABLE","请选择可记账的末级会计科目",422)
    if inv.direction!="input" and (p.payer_type!="company" or p.payer_user_id is not None or p.reimbursement_intent!="none"):
        fail("PAYER_ONLY_INPUT","个人垫付及报销登记仅适用于取得发票",422)
    if p.payer_type=="employee":
        intent=expense_payment_intent(db,u,new_project.entity_id,new_project.business_line_id,
            new_project.id,p.payer_type,p.payer_user_id,p.reimbursement_intent)
    else:
        if p.payer_user_id is not None or p.reimbursement_intent!="none":
            fail("PAYER_INTENT","公司付款不能指定个人或报销状态",422)
        intent="none"

    reason=p.reason.strip()
    new_claim_id=claim_id
    old_values={"target_id":claim["target_id"],"claim_id":claim_id,
        "account_id":old_link.account_id if old_link else None,
        "payer_type":old_link.payer_type if old_link else "company",
        "payer_user_id":old_link.payer_user_id if old_link else None,
        "reimbursement_intent":old_link.reimbursement_intent if old_link else "none"}
    if moving:
        db.execute(update(classify).where(classify.c.id==claim_id,classify.c.active.is_(True)).values(
            active=False,released_at=func.now(),released_by=u.id,release_reason="更正领取项目："+reason))
        new_claim_id=db.execute(insert(classify).values(allocation_id=allocation["id"],target_id=p.target_id,
            net=claim["net"],tax=claim["tax"],reason="修改领取项目："+reason,created_by=u.id).returning(classify.c.id)).scalar_one()
    if old_link and not moving:
        old_link.account_id=p.account_id
        old_link.payer_type=p.payer_type
        old_link.payer_user_id=p.payer_user_id
        old_link.reimbursement_intent=intent
    elif moving:
        if old_link:
            db.add(ExhibitionInvoiceLink(project_id=new_project.id,claim_id=new_claim_id,
                account_id=p.account_id,note=old_link.note,created_by=u.id,payer_type=p.payer_type,
                payer_user_id=p.payer_user_id,reimbursement_intent=intent))
        else:
            db.add(ExhibitionInvoiceLink(project_id=new_project.id,claim_id=new_claim_id,
                account_id=p.account_id,note=reason,created_by=u.id,payer_type=p.payer_type,
                payer_user_id=p.payer_user_id,reimbursement_intent=intent))
    else:
        db.add(ExhibitionInvoiceLink(project_id=new_project.id,claim_id=new_claim_id,
            account_id=p.account_id,note=reason,created_by=u.id,payer_type=p.payer_type,
            payer_user_id=p.payer_user_id,reimbursement_intent=intent))
    bump(db,inv.id,version(db,inv.id))
    audit(db,u,"invoice.project.move" if moving else "invoice.project.edit",claim_id,
        old_values,
        {"target_id":p.target_id,"claim_id":new_claim_id,"reason":reason,"account_id":p.account_id,
         "payer_type":p.payer_type,"payer_user_id":p.payer_user_id,"reimbursement_intent":intent,
         "invoice_no":inv.invoice_no,"allocation_id":allocation["id"]})
    result=allocation_view(db,dict(allocation));result["version"]=version(db,inv.id)
    db.commit()
    return result


@router.get("/project/claims/history")
def claim_history(allocation_id:int,db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    """Full claim trail for one allocation: active and released rows are both kept."""
    a=db.execute(select(alloc).where(alloc.c.id==allocation_id)).mappings().first()
    if not a:fail("NOT_FOUND","分配不存在",404)
    inv=invoice(db,a["invoice_id"])
    if not set(u.roles)&set(FINANCE):check_scope(db,u,inv.entity_id,a["business_line_id"])
    items=[]
    for c in rows(db,select(classify).where(classify.c.allocation_id==allocation_id).order_by(classify.c.id.desc())):
        from app.modules.projects.cost_claims import check_target_access
        check_target_access(db,u,c["target_id"])
        t=db.execute(select(targets.c.code,targets.c.name).where(targets.c.id==c["target_id"])).mappings().first()
        owner=db.get(User,c["created_by"]) if c["created_by"] else None
        releaser=db.get(User,c["released_by"]) if c["released_by"] else None
        items.append({**money_dict(c),"target_code":t["code"] if t else None,"target_name":t["name"] if t else None,
            "claimed_by_name":getattr(owner,"display_name",None) if owner else None,
            "released_by_name":getattr(releaser,"display_name",None) if releaser else None})
    return {"allocation_id":allocation_id,"invoice_no":inv.invoice_no,"items":items}


@router.get("/project/archive")
def project_archive(entity_id:int,business_line_id:int,target_id:int,direction:str|None=Query(None,pattern="^(input|output)$"),db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    """Meeting financial archive: only claimed amounts, never the whole invoice."""
    check_scope(db,u,entity_id,business_line_id)
    from app.modules.projects.cost_claims import check_target_access
    check_target_access(db,u,target_id)
    tgt=db.execute(select(targets).where(targets.c.id==target_id,targets.c.entity_id==entity_id,
        targets.c.business_line_id==business_line_id)).mappings().first()
    if not tgt: fail("NOT_FOUND","会议不存在",404)
    q=select(classify).where(classify.c.target_id==target_id,classify.c.active.is_(True)).order_by(classify.c.id)
    items=[]
    for c in rows(db,q):
        a=db.execute(select(alloc).where(alloc.c.id==c["allocation_id"])).mappings().first()
        if not a or not a["active"]: continue
        inv=invoice(db,a["invoice_id"])
        if direction and inv.direction!=direction: continue
        items.append({"allocation_id":a["id"],"invoice_id":inv.id,"invoice_no":inv.invoice_no,
            "direction":inv.direction,"issue_date":inv.issue_date,"counterparty_name":inv.counterparty_name,
            "currency":inv.currency_code,"net":str(c["net"]),"tax":str(c["tax"]),
            "claimed_at":c["created_at"].isoformat() if c["created_at"] else None,"reason":c["reason"]})
    return {"target":dict(tgt),"items":items,"count":len(items),
        "total_net":str(sum((Decimal(x["net"]) for x in items),Decimal("0"))),
        "total_tax":str(sum((Decimal(x["tax"]) for x in items),Decimal("0")))}


@router.get("/admin/memberships")
def memberships(user_id:int|None=None,db:Session=Depends(get_db),u:CurrentUser=Depends(require_roles("owner"))):
    q=select(scope)
    if user_id is not None:q=q.where(scope.c.user_id==user_id)
    return rows(db,q.order_by(scope.c.user_id,scope.c.entity_id,scope.c.business_line_id))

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
    invalidate_cache("scopes:")
    return {"ok":True}

SCOPES_CACHE_TTL_SECONDS = 120.0

@router.get("/project/scopes")
def my_scopes(db:Session=Depends(get_db),u:CurrentUser=Depends(get_current_user)):
    def load():
        q=select(Entity.id.label("entity_id"),Entity.name.label("entity_name"),BusinessLine.id.label("business_line_id"),BusinessLine.code.label("business_line_code"),BusinessLine.name.label("business_line_name"))
        if "owner" in u.roles:
            from sqlalchemy import true
            q=q.select_from(Entity).join(BusinessLine,true()).add_columns(literal(True).label("can_classify"))
            return rows(db,q.where(Entity.is_active.is_(True),BusinessLine.is_active.is_(True),BusinessLine.code.in_(CODES)))
        base_rows = rows(db, q.select_from(scope).join(Entity,Entity.id==scope.c.entity_id).join(BusinessLine,BusinessLine.id==scope.c.business_line_id).where(scope.c.user_id==u.id,Entity.is_active.is_(True),BusinessLine.is_active.is_(True),BusinessLine.code.in_(CODES)).add_columns(scope.c.can_classify))
        if set(u.roles)&set(FINANCE):
            from sqlalchemy import true
            coffee_rows = rows(db, select(Entity.id.label("entity_id"),Entity.name.label("entity_name"),BusinessLine.id.label("business_line_id"),BusinessLine.code.label("business_line_code"),BusinessLine.name.label("business_line_name"),literal(True).label("can_classify")).select_from(Entity).join(BusinessLine,true()).where(Entity.is_active.is_(True),BusinessLine.is_active.is_(True),BusinessLine.code=="coffee"))
            by_key = {(r["entity_id"], r["business_line_id"]): r for r in base_rows}
            for cr in coffee_rows:
                by_key[(cr["entity_id"], cr["business_line_id"])] = cr
            return list(by_key.values())
        return base_rows
    return get_or_set(f"scopes:{u.id}:{','.join(sorted(u.roles))}", SCOPES_CACHE_TTL_SECONDS, load)

@router.get("/capabilities")
def capabilities(u:CurrentUser=Depends(get_current_user)):
    from dataclasses import asdict
    from .module_contracts import MODULES
    return [asdict(m) for m in MODULES]

@router.post("/finance/invoices/{invoice_id}/draft")
def invoice_expense_draft(invoice_id: int, options: invoice_drafts.DraftOptions,
                          db: Session = Depends(get_db), u: CurrentUser = Depends(require_roles(*FINANCE))):
    from app.modules.ledger.models import JournalEntry
    from app.modules.ledger.service import create_journal_entry
    inv = invoice(db, invoice_id, lock=True)
    if inv.direction != "input":
        fail("INPUT_ONLY", "只支持取得发票")
    if inv.journal_entry_id:
        journal = db.get(JournalEntry, inv.journal_entry_id)
        if not journal or journal.entity_id != inv.entity_id:
            fail("INVALID_LINK", "请核对原凭证关联")
        result = {"entry": journal.entry_no, "status": journal.status}
        if getattr(journal,"source_type",None) == invoice_drafts.SOURCE and (journal.source_id or "").startswith("batch-"):
            result["sources"] = invoice_batch.trace(db, journal)["sources"]
        if journal.status == "posted" and journal.source_type == invoice_drafts.SOURCE:
            result["payable"] = invoice_drafts.payable_view(db, inv, journal)
        return result
    from app.modules.ledger.models import Account
    selected_account = db.get(Account, options.account_id) if options.account_id else None
    expense_selected = bool(selected_account and getattr(selected_account, "category", None) == "expense")
    if not options.prepare_purchase and not expense_selected and any(active_line(db, a["business_line_id"]).code == "coffee" for a in allocations(db, inv.id)):
        return {"coffee": invoice_drafts.coffee_entries(db, inv)}
    guard(db, inv, options.version)
    receipts = []
    payload = invoice_drafts.build(db, inv, options, receipts)
    preview = payload.model_dump(mode="json")
    if not options.confirm:
        return {"preview": preview}
    if options.preview != preview:
        fail("STALE_PREVIEW", "制单内容已变化，请重新预览")
    if db.scalar(select(JournalEntry.id).where(JournalEntry.idempotency_key == payload.idempotency_key)):
        fail("EXISTING_ENTRY", "已有同源凭证，请核对关联")
    entry = create_journal_entry(db, payload, u, auto_post=False, commit=False)
    inv.journal_entry_id = entry.id
    for receipt in receipts:
        receipt.journal_entry_id = entry.id
    result = {"entry": entry.entry_no, "status": entry.status}
    db.commit()
    return result


@router.post("/finance/invoices/{invoice_id}/settlement/{tx_id}")
def request_invoice_settlement(invoice_id: int, tx_id: int, db: Session = Depends(get_db),
                               u: CurrentUser = Depends(require_roles(*FINANCE))):
    from app.modules.ledger.models import JournalEntry, SubledgerItem
    from app.modules.treasury.models import BankTransaction
    from app.modules.treasury.schemas import BankTxClaimRequest
    from app.modules.treasury.service import claim_bank_transaction
    inv = invoice(db, invoice_id, lock=True)
    journal = db.get(JournalEntry, inv.journal_entry_id) if inv.journal_entry_id else None
    invoice_drafts.check(journal and journal.entity_id == inv.entity_id and journal.status == "posted"
                         and journal.source_type == invoice_drafts.SOURCE and (journal.source_id == str(inv.id) or journal.source_id.startswith("batch-"))
                         and inv.tax_status != "void" and not inv.is_red, "发票或原凭证状态已变化")
    invoice_drafts.check(not db.scalar(select(Invoice.id).where(Invoice.original_invoice_id == inv.id,
                         Invoice.is_red, Invoice.tax_status != "void").limit(1)), "发票存在红冲，请核对未付余额")
    tx = db.scalar(select(BankTransaction).where(BankTransaction.entity_id == inv.entity_id,
                   BankTransaction.id == tx_id).with_for_update())
    invoice_drafts.check(tx, "流水不存在或主体不符")
    item = db.scalar(select(SubledgerItem).where(SubledgerItem.entity_id == inv.entity_id,
                     SubledgerItem.journal_entry_id == journal.id, SubledgerItem.source_id == str(inv.id),
                     SubledgerItem.source_type == invoice_drafts.SOURCE, SubledgerItem.item_type.in_(("ap","employee_ap"))).with_for_update())
    invoice_drafts.check(item, "未找到应付子账")
    view = invoice_drafts.payable_view(db, inv, journal)
    invoice_drafts.check(view and view["id"] == item.id and any(x["id"] == tx.id for x in view["candidates"]),
                         "流水已被处理或不再匹配，请刷新后重试")
    return claim_bank_transaction(db, tx.id, BankTxClaimRequest(
        accounting_mode="subledger", subledger_item_id=item.id, business_line_id=item.business_line_id,
        note=f"发票 {inv.invoice_no} 核销应付 {item.item_no}"), u)


@router.post("/finance/input-batch")
def input_batch(options: invoice_batch.Batch, db: Session = Depends(get_db),
                u: CurrentUser = Depends(require_roles(*FINANCE))):
    return invoice_batch.draft(db, options, u)


@router.get("/finance/input-details/{invoice_id}")
def input_details(invoice_id: int, db: Session = Depends(get_db),
                  u: CurrentUser = Depends(require_roles(*FINANCE))):
    from app.modules.treasury.models import BankTransaction as Tx
    inv = invoice(db, invoice_id)
    txs = db.scalars(select(Tx).where(Tx.entity_id == inv.entity_id, Tx.direction == "out",
        Tx.period_ym == inv.period_ym, Tx.tx_date >= inv.issue_date, Tx.claim_status == "unclaimed",
        Tx.amount <= inv.total_amount, Tx.currency_code == "CNY").order_by(Tx.tx_date.desc()))
    return {"items":invoice_batch.details(db,inv), "projects":invoice_batch.project_options(db,inv,u), "bank":[{"value":t.id,
            "label":f"{t.tx_date} {t.counterparty_raw} ¥{t.amount:.2f} {t.source_key}"} for t in txs]}
