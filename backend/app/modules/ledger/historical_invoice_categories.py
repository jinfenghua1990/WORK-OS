"""Import Lemon invoice business types as historical evidence, without changing claims."""
import json
import hashlib
import re
from collections import defaultdict, Counter
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, String, func, select, text
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.core.config import get_settings
from app.core.database import Base, get_db
from app.core.deployment_targets import raw_archive_ready
from app.core.errors import AppError
from app.core.storage import StorageBackend
from app.modules.evidence import service as evidence
from app.modules.evidence.router import get_storage, read_evidence_upload
from app.modules.foundation.deps import CurrentUser, require_roles
from app.modules.foundation.models import Entity
from app.modules.foundation.service import write_audit_log
from app.modules.treasury.models import Invoice, InvoiceLine
from .historical import READ, WRITE
from .historical import HistoricalVoucher

router = APIRouter(prefix="/api/v1/ledger/historical/invoice-categories", tags=["historical-ledger"])

# Navigation suggestions based on the imported business type.
INVOICE_DESTINATIONS = {
    "采购支出": ("采购入库", "/coffee/purchase/receipts", "采购单、到货批次、应付对象"),
    "销售收入": ("销项发票", "/treasury/invoices-out", "销售单或会务合同、收入确认依据"),
    "福利费": ("进项费用分配", "/treasury/invoices-assignment", "福利用途、承担主体、受益对象"),
    "差旅费": ("进项费用分配", "/treasury/invoices-assignment", "出差人、行程、项目及报销单"),
    "交通费": ("进项费用分配", "/treasury/invoices-assignment", "乘用人、行程及费用归属"),
    "信息技术服务费": ("进项费用分配", "/treasury/invoices-assignment", "服务合同、期间及费用归属"),
    "办公费": ("进项费用分配", "/treasury/invoices-assignment", "领用记录及费用归属"),
    "固定资产": ("资产管理", "/accounting/fixed-assets", "资产卡片、启用日期及折旧政策"),
    "普票税金入成本": ("成本核对", "/coffee/analytics/profit", "发票税额处理依据及成本来源"),
    "服务费": ("进项费用分配", "/treasury/invoices-assignment", "服务内容、合同及受益期间"),
    "仓储费": ("采购与库存", "/coffee/purchase/receipts", "仓储合同、费用归属及成本处理"),
    "业务招待费": ("进项费用分配", "/treasury/invoices-assignment", "招待事项、费用归属及税务依据"),
}

SUBJECT_HINTS = {
    "采购支出": ("1403", "1405", "1411"),
    "销售收入": ("5001", "5051"),
    "福利费": ("5602016", "5601"),
    "差旅费": ("5601", "5602"),
    "交通费": ("5601", "5602"),
    "信息技术服务费": ("5601", "5602"),
    "办公费": ("5601", "5602"),
    "固定资产": ("1601",),
    "仓储费": ("1405", "5601", "5602"),
    "服务费": ("5601", "5602"),
    "业务招待费": ("5601", "5602"),
}

TARGET_KINDS = {
    "采购支出": "procurement", "销售收入": "sales", "福利费": "expense", "差旅费": "expense",
    "交通费": "expense", "信息技术服务费": "expense", "办公费": "expense",
    "仓储费": "expense", "服务费": "expense", "业务招待费": "expense",
}


def invoice_target_proposal(row, targets):
    """Only suggest existing targets with matching scope, kind and exact name."""
    kind = TARGET_KINDS.get(row.get("category"))
    names = {row.get("category"), *(s["name"] for s in row.get("subject_candidates", []))} - {None, ""}
    scopes = set(row.get("business_line_ids") or [])
    codes = set(row.get("business_line_codes") or [])
    matches = [t for t in targets if t["business_line_id"] in scopes and t["kind"] == kind
               and t["name"] in names]
    if not row.get("category"):
        status, action = "缺少历史类型", "核对柠檬云发票业务类型"
    elif not kind:
        status, action = "需专项核算", "核对资产或税额处理依据"
    elif not scopes:
        status, action = "业务范围待确认", "核对发票业务分配"
    elif codes == {"shared"}:
        status, action = "公共费用待细分", "公共分摊核对费用用途和分摊依据，无需项目领取"
        matches = []
    elif codes == {"coffee"}:
        links = row.get("coffee_links") or []
        if row.get("direction") == "output":
            status, action = "咖啡销售单待核", "核对实际销售单及销项发票关联"
        else:
            status, action = ("咖啡已有单据关联", "核对已有采购关联金额及来源") if any(
                link["status"] == "active" for link in links) else ("咖啡单据待核", "核对实际采购单及进项发票关联")
        matches = []
    else:
        status = "目标待建立" if not matches else "目标候选待确认" if len(matches) == 1 else "多个目标待确认"
        action = "核对真实项目或业务单据后领取"
    return {"target_kind": kind, "target_candidates": matches,
            "proposal_status": status, "suggested_action": action}


def invoice_source_reference_review(invoices, sales, purchases):
    """Resolve only explicit source identifiers within the same entity."""
    index = {"output": defaultdict(set), "input": defaultdict(set)}
    for order in sales:
        raw = order.raw_31_json or {}
        for key in (order.order_no, order.source_key, raw.get("订单编号"), raw.get("网店订单号")):
            if key is not None and str(key).strip():
                index["output"][str(key).strip()].add(order.id)
    for source in purchases:
        if source.platform_order_no:
            index["input"][source.platform_order_no.strip()].add(source.id)
    rows = []
    for inv in invoices:
        for ref in dict.fromkeys(str(x).strip() for x in (inv.source_order_refs or []) if str(x).strip()):
            ids = sorted(index.get(inv.direction, {}).get(ref, set()))
            rows.append({"invoice_id": inv.id, "number": inv.invoice_no, "direction": inv.direction,
                "reference": ref, "candidate_ids": ids, "status": "唯一候选" if len(ids) == 1 else
                "多个候选" if ids else "本地未找到"})
    return rows


def load_invoice_source_reference_review(db, entity_id):
    from app.modules.coffee.models import SalesOrderLedger, PurchaseSource
    invoices = db.scalars(select(Invoice).where(Invoice.entity_id == entity_id,
        Invoice.issue_date < date(2026, 6, 1))).all()
    sales = db.scalars(select(SalesOrderLedger).where(SalesOrderLedger.entity_id == entity_id,
        SalesOrderLedger.order_date < date(2026, 6, 1))).all()
    purchases = db.scalars(select(PurchaseSource).where(PurchaseSource.entity_id == entity_id)).all()
    return invoice_source_reference_review(invoices, sales, purchases)


@router.get("/source-order-references")
def historical_source_order_references(entity_id: int, offset: int = 0, limit: int = 50,
        _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    if offset < 0 or not 1 <= limit <= 200:
        raise AppError("COVERAGE_PAGE_INVALID", "分页参数无效", status_code=422)
    rows = load_invoice_source_reference_review(db, entity_id)
    return {"total": len(rows), "summary": dict(Counter(r["status"] for r in rows)),
            "rows": rows[offset:offset+limit], "posting_allowed": False}


@router.get("/reconstruction-proposals")
def invoice_reconstruction_proposals(entity_id: int, offset: int = 0, limit: int = 50,
        _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    if offset < 0 or not 1 <= limit <= 200:
        raise AppError("COVERAGE_PAGE_INVALID", "分页参数无效", status_code=422)
    rows = build_invoice_reconstruction_proposals(db, entity_id)
    summary = Counter(r["proposal_status"] for r in rows)
    return {"total": len(rows), "summary": dict(summary), "rows": rows[offset:offset+limit],
            "posting_allowed": False}


def build_invoice_reconstruction_proposals(db: Session, entity_id: int):
    rows = coverage_rows(db, entity_id)
    scopes, codes = defaultdict(set), defaultdict(set)
    for invoice_id, line_id, code in db.execute(text("""
        SELECT a.invoice_id,a.business_line_id,b.code FROM biz_invoice_allocations a
        JOIN invoices i ON i.id=a.invoice_id JOIN business_lines b ON b.id=a.business_line_id
        WHERE i.entity_id=:eid AND a.active
    """), {"eid": entity_id}):
        scopes[invoice_id].add(line_id)
        codes[invoice_id].add(code)
    targets = [dict(r) for r in db.execute(text("""
        SELECT id,business_line_id,code,name,kind FROM biz_classification_targets
        WHERE entity_id=:eid AND active
    """), {"eid": entity_id}).mappings()]
    from app.modules.coffee.models import CoffeePurchaseFinanceLink
    coffee_links = defaultdict(list)
    for link in db.scalars(select(CoffeePurchaseFinanceLink).where(
            CoffeePurchaseFinanceLink.entity_id == entity_id,
            CoffeePurchaseFinanceLink.link_kind == "invoice",
            CoffeePurchaseFinanceLink.status != "released")):
        coffee_links[link.target_id].append({"purchase_source_id": link.purchase_source_id,
            "goods_receipt_id": link.goods_receipt_id, "status": link.status,
            "match_mode": link.match_mode, "amount": str(link.linked_amount) if link.linked_amount is not None else None})
    known = {r["invoice_id"] for r in rows}
    for inv in db.scalars(select(Invoice).where(Invoice.entity_id == entity_id,
            Invoice.issue_date < date(2026, 6, 1))):
        if inv.id not in known:
            rows.append({"invoice_id": inv.id, "number": inv.invoice_no, "direction": inv.direction,
                "date": str(inv.issue_date), "total": str(inv.total_amount), "category": "",
                "subject_candidates": [], "businesses": [], "allocation": "待核"})
    for row in rows:
        row["business_line_ids"] = sorted(scopes[row["invoice_id"]])
        row["business_line_codes"] = sorted(codes[row["invoice_id"]])
        row["coffee_links"] = coffee_links[row["invoice_id"]]
        row.update(invoice_target_proposal(row, targets))
    rows.sort(key=lambda r: (r["date"], r["invoice_id"]), reverse=True)
    return rows


def invoice_line_review(invoice, lines):
    """Preserve source lines and check totals without assigning expense accounts."""
    net = sum((line.amount_excl_tax for line in lines), Decimal(0))
    tax = sum((line.tax_amount for line in lines), Decimal(0))
    total = sum((line.total_amount for line in lines), Decimal(0))
    return {"invoice_id": invoice.id, "number": invoice.invoice_no, "line_count": len(lines),
        "multiple_rates": len({line.tax_rate for line in lines}) > 1,
        "totals_match": bool(lines) and (net, tax, total) == (invoice.amount_excl_tax, invoice.tax_amount, invoice.total_amount),
        "lines": [{"line_no": l.line_no, "item_name": l.item_name, "tax_rate": str(l.tax_rate),
                   "net": str(l.amount_excl_tax), "tax": str(l.tax_amount), "total": str(l.total_amount)}
                  for l in lines]}


@router.get("/line-review")
def historical_line_review(entity_id: int, multiple_only: bool = False,
        offset: int = 0, limit: int = 50, _: CurrentUser = Depends(require_roles(*READ)),
        db: Session = Depends(get_db)):
    if offset < 0 or not 1 <= limit <= 200:
        raise AppError("COVERAGE_PAGE_INVALID", "分页参数无效", status_code=422)
    invoices = db.scalars(select(Invoice).where(Invoice.entity_id == entity_id,
        Invoice.issue_date < date(2026, 6, 1)).order_by(Invoice.issue_date.desc(), Invoice.id.desc())).all()
    groups = defaultdict(list)
    for line in db.scalars(select(InvoiceLine).join(Invoice, Invoice.id == InvoiceLine.invoice_id)
            .where(Invoice.entity_id == entity_id, Invoice.issue_date < date(2026, 6, 1))
            .order_by(InvoiceLine.invoice_id, InvoiceLine.line_no)):
        groups[line.invoice_id].append(line)
    rows = [invoice_line_review(inv, groups[inv.id]) for inv in invoices]
    summary = {"invoices": len(rows), "multiple_lines": sum(r["line_count"] > 1 for r in rows),
               "multiple_rates": sum(r["multiple_rates"] for r in rows),
               "totals_mismatch": sum(not r["totals_match"] for r in rows)}
    if multiple_only:
        rows = [r for r in rows if r["line_count"] > 1 or not r["totals_match"]]
    return {"summary": summary, "total": len(rows), "rows": rows[offset:offset + limit]}


def subject_candidates(category, references):
    """Only suggest subjects found in explicitly referenced historical vouchers."""
    prefixes = SUBJECT_HINTS.get(category, ())
    return [s for s in references if str(s["code"]).startswith(prefixes)] if prefixes else []


def amount_candidates(category, period, amounts, vouchers):
    """Return matching lines for review. Amount and period do not establish a link."""
    prefixes = SUBJECT_HINTS.get(category, ())
    values = {abs(Decimal(str(a))) for a in amounts if a is not None and Decimal(str(a)) != 0}
    result = []
    if not prefixes or not values:
        return result
    for voucher in vouchers:
        if voucher.period_ym != period:
            continue
        for index, line in enumerate(voucher.lines, 1):
            code = str(line.get("subject_code") or "")
            memo = str(line.get("memo") or "")
            if not code.startswith(prefixes) or any(s in memo for s in ("结转损益", "结转销售成本")):
                continue
            debit = Decimal(str(line.get("debit") or 0))
            credit = Decimal(str(line.get("credit") or 0))
            if abs(debit - credit) in values:
                result.append({"voucher_id": voucher.id, "voucher_no": voucher.voucher_no,
                    "period": period, "line_no": index, "code": code,
                    "name": str(line.get("subject_name") or ""), "memo": memo,
                    "amount": str(abs(debit - credit))})
    return result


class HistoricalInvoiceCategory(Base):
    __tablename__ = "historical_invoice_categories"
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), unique=True)
    category: Mapped[str] = mapped_column(String(120))
    source_voucher: Mapped[str] = mapped_column(String(200))
    source_sha256: Mapped[str] = mapped_column(String(64))
    source_object_key: Mapped[str] = mapped_column(String(200))
    evidence_file_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_files.id"))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


def parse_snapshot(data: bytes, entity_name: str):
    try:
        doc = json.loads(data, parse_float=Decimal)
        if doc["account"] != entity_name or set(doc["directions"]) != {"input", "output"}:
            raise ValueError()
        result = []
        seen = set()
        for direction, records in doc["directions"].items():
            for r in records:
                number = str(r["发票号码"]).strip()
                category = str(r.get("业务类型") or "").strip()
                issued = date.fromisoformat(str(r["开票日期"])[:10])
                total = Decimal(str(r["价税合计"]))
                voucher = str(r.get("关联凭证") or "").strip()
                if not number or not category or len(category) > 120 or len(voucher) > 200 or not total.is_finite():
                    raise ValueError()
                key = direction, number
                if key in seen:
                    raise ValueError()
                seen.add(key)
                result.append((direction, number, issued, total, category, voucher))
        if not 0 < len(result) <= 10000:
            raise ValueError()
        return result
    except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
        raise AppError("CATEGORY_SNAPSHOT_INVALID", "分类文件格式、主体或数据无效", status_code=422) from exc


def reconcile(db, entity_id, records):
    require_schema(db)
    invoices = {(i.direction, i.invoice_no): i for i in db.scalars(select(Invoice).where(
        Invoice.entity_id == entity_id, Invoice.invoice_no.in_([r[1] for r in records])))}
    existing = {r.invoice_id: r for r in db.scalars(select(HistoricalInvoiceCategory).where(
        HistoricalInvoiceCategory.invoice_id.in_([i.id for i in invoices.values()])))}
    ready, issues, duplicates = [], [], 0
    for direction, number, issued, total, category, voucher in records:
        inv = invoices.get((direction, number))
        if not inv or inv.issue_date != issued or inv.total_amount != total or inv.currency_code != "CNY":
            issues.append({"number": number, "reason": "发票不存在或日期、金额、币种不符"})
        elif inv.id in existing:
            old = existing[inv.id]
            if (old.category, old.source_voucher) != (category, voucher):
                issues.append({"number": number, "reason": "已有不同的历史分类"})
            else:
                duplicates += 1
        else:
            ready.append((inv.id, category, voucher))
    return ready, issues, duplicates


def require_schema(db):
    if not db.scalar(select(func.to_regclass("public.historical_invoice_categories"))):
        raise AppError("CATEGORY_MIGRATION_REQUIRED", "历史分类表尚未完成数据库迁移，请使用部署迁移账号执行 0051", status_code=409)


@router.get("")
def list_categories(entity_id: int, _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    require_schema(db)
    rows = db.execute(select(Invoice.direction, HistoricalInvoiceCategory.category, func.count(),
        func.sum(Invoice.amount_excl_tax), func.sum(Invoice.tax_amount), func.sum(Invoice.total_amount))
        .join(HistoricalInvoiceCategory, HistoricalInvoiceCategory.invoice_id == Invoice.id)
        .where(Invoice.entity_id == entity_id).group_by(Invoice.direction, HistoricalInvoiceCategory.category))
    return [{"direction": d, "category": c, "count": n, "net": str(net), "tax": str(tax), "total": str(total)}
            for d, c, n, net, tax, total in rows]


def coverage_rows(db: Session, entity_id: int):
    """Inspect actual allocation and classification amounts for each historical invoice."""
    invoices = db.execute(select(Invoice, HistoricalInvoiceCategory.category)
        .join(HistoricalInvoiceCategory, HistoricalInvoiceCategory.invoice_id == Invoice.id)
        .where(Invoice.entity_id == entity_id, Invoice.issue_date < date(2026, 6, 1))).all()
    allocations = defaultdict(list)
    for row in db.execute(text("""
        SELECT a.invoice_id, a.id, a.net, a.tax, b.name AS business_name,
          coalesce(sum(c.net) FILTER (WHERE c.active),0) AS classified_net,
          coalesce(sum(c.tax) FILTER (WHERE c.active),0) AS classified_tax,
          array_remove(array_agg(DISTINCT t.kind) FILTER (WHERE c.active AND t.id IS NOT NULL),NULL) AS kinds
        FROM biz_invoice_allocations a JOIN business_lines b ON b.id=a.business_line_id
        JOIN invoices i ON i.id=a.invoice_id
        LEFT JOIN biz_invoice_classifications c ON c.allocation_id=a.id AND c.active
        LEFT JOIN biz_classification_targets t ON t.id=c.target_id
        WHERE a.active AND i.entity_id=:eid GROUP BY a.invoice_id,a.id,a.net,a.tax,b.name
    """), {"eid": entity_id}).mappings():
        allocations[row["invoice_id"]].append(row)
    references = defaultdict(set)
    for row in db.execute(text("""
        SELECT DISTINCT i.id AS invoice_id, l->>'subject_code' AS code, l->>'subject_name' AS name
        FROM historical_vouchers h CROSS JOIN LATERAL jsonb_array_elements(h.lines) l
        CROSS JOIN LATERAL regexp_matches(coalesce(l->>'memo',''), '[0-9]{8,32}', 'g') AS m(parts)
        JOIN invoices i ON i.entity_id=h.entity_id AND i.invoice_no=m.parts[1]
        WHERE h.entity_id=:eid AND h.period_ym<'2026-06'
    """), {"eid": entity_id}).mappings():
        references[row["invoice_id"]].add((row["code"] or "", row["name"] or ""))
    vouchers_by_period = defaultdict(list)
    for voucher in db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
            HistoricalVoucher.period_ym < "2026-06")):
        vouchers_by_period[voucher.period_ym].append(voucher)
    result = []
    for inv, category in invoices:
        parts = allocations[inv.id]
        allocated = bool(parts) and sum((p["net"] for p in parts), Decimal(0)) == inv.amount_excl_tax and sum((p["tax"] for p in parts), Decimal(0)) == inv.tax_amount
        classified = allocated and all(p["net"] == p["classified_net"] and p["tax"] == p["classified_tax"] and p["kinds"] for p in parts)
        subjects = [{"code": code, "name": name} for code, name in sorted(references[inv.id])]
        candidates = [] if subjects else amount_candidates(category, inv.issue_date.strftime("%Y-%m"),
            [inv.amount_excl_tax, inv.total_amount], vouchers_by_period[inv.issue_date.strftime("%Y-%m")])
        result.append({"invoice_id": inv.id, "number": inv.invoice_no, "direction": inv.direction,
            "category": category, "date": str(inv.issue_date), "total": str(inv.total_amount),
            "allocation": "完整" if allocated else "金额不完整" if parts else "未分配",
            "classification": "完整" if classified else "待细分",
            "businesses": sorted({p["business_name"] for p in parts}),
            "voucher_subjects": subjects, "subject_candidates": subject_candidates(category, subjects),
            "amount_candidates": candidates,
            "target_kinds": sorted({k for p in parts for k in (p["kinds"] or [])}),
            "tax_status": inv.tax_status, "has_project": inv.project_id is not None,
            "has_live_journal": inv.journal_entry_id is not None})
    return result


@router.get("/coverage")
def invoice_coverage(entity_id: int, offset: int = 0, limit: int = 50, category: str | None = None,
                     _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    if offset < 0 or not 1 <= limit <= 200:
        raise AppError("COVERAGE_PAGE_INVALID", "分页参数无效", status_code=422)
    rows = coverage_rows(db, entity_id)
    counts = Counter((r["direction"], r["category"], r["allocation"], r["classification"]) for r in rows)
    if category:
        rows = [r for r in rows if r["category"] == category]
    rows.sort(key=lambda r: (r["date"], r["invoice_id"]), reverse=True)
    return {"summary": [{"direction": d, "category": c, "allocation": a, "classification": k, "count": n}
                        for (d,c,a,k),n in sorted(counts.items())], "total": len(rows), "rows": rows[offset:offset+limit]}


@router.get("/mapping")
def historical_category_mapping(entity_id: int, _: CurrentUser = Depends(require_roles(*READ)),
                                db: Session = Depends(get_db)):
    """Summarize historical evidence without creating operational allocations."""
    rows = coverage_rows(db, entity_id)
    groups = {}
    for row in rows:
        key = (row["direction"], row["category"])
        group = groups.setdefault(key, {"direction": key[0], "category": key[1], "count": 0,
            "businesses": Counter(), "subjects": Counter(), "without_reference": 0,
            "without_project": 0, "pending_tax": 0, "unclassified": 0})
        group["count"] += 1
        group["businesses"].update(row["businesses"])
        group["subjects"].update({s["code"] + " " + s["name"] for s in row["voucher_subjects"]})
        group["without_reference"] += not bool(row["voucher_subjects"])
        group["without_project"] += not row["has_project"]
        group["pending_tax"] += row["tax_status"] == "pending"
        group["unclassified"] += row["classification"] != "完整"
    def destination(category):
        name, path, evidence = INVOICE_DESTINATIONS.get(category, ("发票复核", "/treasury/invoices-assignment", "核对原始单据"))
        return {"destination": name, "path": path, "evidence_needed": evidence}
    return [{**g, **destination(g["category"]), "businesses": sorted(g["businesses"]), "subjects": sorted(g["subjects"])}
            for g in sorted(groups.values(), key=lambda g: (g["direction"], -g["count"], g["category"]))]


@router.get("/uncategorized")
def historical_uncategorized(entity_id: int, offset: int = 0, limit: int = 50,
                            _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    if offset < 0 or not 1 <= limit <= 200:
        raise AppError("COVERAGE_PAGE_INVALID", "分页参数无效", status_code=422)
    conditions = (Invoice.entity_id == entity_id, Invoice.issue_date < date(2026, 6, 1),
                  HistoricalInvoiceCategory.id.is_(None))
    base = select(Invoice).outerjoin(HistoricalInvoiceCategory, HistoricalInvoiceCategory.invoice_id == Invoice.id).where(*conditions)
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    rows = db.scalars(base.order_by(Invoice.issue_date.desc(), Invoice.id.desc()).offset(offset).limit(limit))
    return {"total": total, "rows": [{"id": r.id, "number": r.invoice_no, "date": str(r.issue_date),
        "direction": r.direction, "total": str(r.total_amount), "tax_status": r.tax_status,
        "source_system": r.source_system} for r in rows]}


def invoice_voucher_subjects(lines, number, total):
    """Attribute only explicitly referenced lines; preserve the remaining voucher context."""
    pattern = re.compile(r"(?<![0-9])" + re.escape(number) + r"(?![0-9])")
    direct = [line for line in lines if pattern.search(str(line.get("memo") or ""))]
    if not direct:
        return {"status":"无明确引用", "attributed_lines": []}
    from .historical_classification import invoice_numbers_in_memo
    shared = any(len(invoice_numbers_in_memo(line.get("memo"))) > 1 for line in direct)
    if shared:
        return {"status":"多票合并待核实", "attributed_lines":[]}
    debit = sum((Decimal(str(l.get("debit") or 0)) for l in lines), Decimal(0))
    credit = sum((Decimal(str(l.get("credit") or 0)) for l in lines), Decimal(0))
    if debit != credit:
        return {"status":"凭证不平衡", "attributed_lines":[]}
    all_numbers = {n for line in lines for n in invoice_numbers_in_memo(line.get("memo"))}
    gross = abs(Decimal(str(total)))
    if all_numbers == {number} and gross > 0 and abs(debit) == gross and abs(credit) == gross:
        return {"status":"单票金额与凭证一致待审核", "attributed_lines":lines}
    # Unreferenced counterparts in a grouped voucher cannot be assigned to one invoice.
    return {"status":"明确摘要引用，金额待核实", "attributed_lines":direct}


@router.get("/{invoice_id}/voucher-references")
def voucher_references(invoice_id: int, _: CurrentUser = Depends(require_roles(*READ)),
                       db: Session = Depends(get_db)):
    """Find explicit invoice numbers in source voucher descriptions."""
    inv = db.get(Invoice, invoice_id)
    if not inv:
        raise AppError("INVOICE_NOT_FOUND", "发票不存在", status_code=404)
    if not re.fullmatch(r"[0-9]{8,32}", inv.invoice_no):
        return []
    rows = db.execute(text("""
        SELECT h.id, h.period_ym, h.voucher_no, h.voucher_date, h.lines
        FROM historical_vouchers h
        WHERE h.entity_id=:entity_id
          AND EXISTS (
            SELECT 1 FROM jsonb_array_elements(h.lines) l
            WHERE coalesce(l->>'memo','') ~ :pattern
          )
        ORDER BY h.period_ym, h.voucher_no
    """), {"entity_id": inv.entity_id, "pattern": "(^|[^0-9])" + inv.invoice_no + "([^0-9]|$)"}).mappings()
    pattern = re.compile(r"(?<![0-9])" + inv.invoice_no + r"(?![0-9])")
    result = []
    for row in rows:
        lines = row["lines"]
        direct = [line for line in lines if pattern.search(str(line.get("memo") or ""))]
        result.append({"id": row["id"], "period_ym": row["period_ym"],
            "voucher_no": row["voucher_no"], "voucher_date": row["voucher_date"],
            "evidence": "凭证摘要明确包含发票号码",
            "matched_subjects": [{"code": line.get("subject_code"), "name": line.get("subject_name")}
                                 for line in direct],
            "voucher_lines": lines,
            **invoice_voucher_subjects(lines, inv.invoice_no, inv.total_amount),
            "scope": "完整凭证分录；合并凭证的金额需另行核实单票归属"})
    return result


@router.post("/preview")
async def preview(entity_id: int = Form(...), file: UploadFile = File(...),
        _: CurrentUser = Depends(require_roles(*WRITE)), db: Session = Depends(get_db)):
    entity = db.get(Entity, entity_id)
    if not entity or not entity.is_active:
        raise AppError("ENTITY_NOT_FOUND", "主体不存在或已停用", status_code=404)
    records = parse_snapshot(await read_evidence_upload(file), entity.name)
    ready, issues, duplicates = reconcile(db, entity_id, records)
    return {"ready": len(ready), "issues": issues, "duplicates": duplicates}


@router.post("/import")
async def import_categories(entity_id: int = Form(...), file: UploadFile = File(...),
        actor: CurrentUser = Depends(require_roles(*WRITE)), db: Session = Depends(get_db),
        storage: StorageBackend = Depends(get_storage)):
    if storage.backend_name != "r2" or not raw_archive_ready(get_settings()):
        raise AppError("CATEGORY_ARCHIVE_REQUIRED", "请先启用原件归档", status_code=409)
    entity = db.get(Entity, entity_id)
    if not entity or not entity.is_active:
        raise AppError("ENTITY_NOT_FOUND", "主体不存在或已停用", status_code=404)
    data = await read_evidence_upload(file)
    records = parse_snapshot(data, entity.name)
    ready, issues, duplicates = reconcile(db, entity_id, records)
    if issues:
        raise AppError("CATEGORY_CONFLICT", "存在不匹配或冲突，请先处理", status_code=409)
    ef, _ = evidence.archive_evidence_file(db, storage, data=data, filename=file.filename or "categories.json",
        content_type="application/json", file_category="lemon_invoice_categories", entity_id=entity_id, actor=actor)
    if ef.entity_id != entity_id or ef.file_category != "lemon_invoice_categories":
        raise AppError("CATEGORY_ARCHIVE_CONFLICT", "原件已归档至其他分类或主体", status_code=409)
    # The snapshot is a structured document, not a tabular import batch.
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"invoice-categories:{entity_id}", 0))))
    ready, issues, duplicates = reconcile(db, entity_id, records)
    if issues:
        raise AppError("CATEGORY_CONFLICT", "分类已变化，请重新核对", status_code=409)
    for invoice_id, category, voucher in ready:
        db.add(HistoricalInvoiceCategory(invoice_id=invoice_id, category=category, source_voucher=voucher,
            source_sha256=hashlib.sha256(data).hexdigest(), source_object_key=ef.object_key,
            evidence_file_id=ef.id, created_by=actor.id))
    write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
        action="historical.invoice_categories.import", resource_type="evidence_file", resource_id=ef.id,
        after_snapshot={"inserted": len(ready), "duplicates": duplicates}, ip_address=actor.ip_address)
    db.commit()
    return {"inserted": len(ready), "duplicates": duplicates, "evidence_file_id": ef.id}
