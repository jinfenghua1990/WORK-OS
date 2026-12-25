"""Read-only business classification of imported historical voucher lines."""
from decimal import Decimal
from datetime import date
import re
from collections import defaultdict

from fastapi import APIRouter, Depends, Query, File, Form, UploadFile
from sqlalchemy import String, func, select, text
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.foundation.deps import CurrentUser, require_roles
from .historical import HistoricalVoucher, READ, WRITE
from .models import Account
from app.modules.treasury.models import TaxReconciliationPeriod
from app.modules.treasury.models import BankTransaction, Invoice
from app.modules.coffee.models import GoodsReceipt, SalesOrderLedger
from .historical_auxiliary import HistoricalAuxiliary, auxiliary_rows, parse_auxiliary
from .historical_trial import HistoricalTrialBalance

router = APIRouter(prefix="/api/v1/ledger/historical", tags=["historical-ledger"])

# Small enterprise accounting subjects. Categories describe accounting evidence.
RULES = (
    ("5001", "收入", "主营业务收入"),
    ("5051", "收入", "其他业务收入"),
    ("5401", "成本", "主营业务成本"),
    ("5402", "成本", "其他业务成本"),
    ("5601", "费用", "销售费用"),
    ("5602", "费用", "管理费用"),
    ("5603", "费用", "财务费用"),
    ("1405", "库存", "库存商品"),
    ("1403", "库存", "原材料"),
    ("1411", "库存", "周转材料"),
    ("2202", "往来", "应付账款"),
    ("1122", "往来", "应收账款"),
    ("2203", "往来", "预收账款"),
    ("1123", "往来", "预付账款"),
    ("1221", "往来", "其他应收款"),
    ("2241", "往来", "其他应付款"),
    ("2211", "薪酬", "应付职工薪酬"),
    ("2221", "税费", "应交税费"),
    ("1002", "资金", "银行存款"),
    ("1001", "资金", "库存现金"),
    ("1012", "资金", "其他货币资金"),
    ("3001", "权益", "实收资本"),
    ("3104", "结转", "利润分配"),
    ("5301", "收入", "营业外收入"),
    ("5403", "税费", "税金及附加"),
    ("1602", "资产", "累计折旧"),
    ("1601", "资产", "固定资产"),
    ("3103", "结转", "本年利润"),
)

# Suggested operational destinations for historical accounting evidence.
WORKFLOW_DESTINATIONS = {
    "收入核算": ("销售与销项发票", "/treasury/invoices-out", "核对销售或会务收入确认单据"),
    "存货核算": ("采购与库存", "/coffee/purchase/receipts", "核对采购到货、库存批次及业务归属"),
    "销售成本结转": ("库存成本", "/coffee/inventory/movements", "核对出库及成本批次"),
    "成本核算": ("成本与库存", "/coffee/analytics/profit", "核对成本来源和收入期间"),
    "费用核算": ("进项与费用分配", "/treasury/invoices-assignment", "核对费用用途及项目领取"),
    "资金收付": ("银行流水分配", "/treasury/bank", "核对原始流水与核销对象"),
    "往来核算": ("往来核算", "/ledger/subledger", "核对应收应付对象及核销"),
    "税费核算": ("税务核对", "/treasury/tax-recon", "核对申报、抵扣及未开票收入"),
    "职工薪酬": ("薪酬核算", "/accounting/payroll", "核对工资、社保及计提明细"),
    "资产折旧": ("资产管理", "/accounting/fixed-assets", "核对资产卡片与折旧期间"),
    "资产核算": ("资产管理", "/accounting/fixed-assets", "核对资产原值与来源"),
    "期末损益结转": ("期末结账", "/ledger/journals", "核对损益结转及期间状态"),
    "权益核算": ("权益账簿", "/ledger/subledger", "核对权益来源及变动"),
    "待人工分类": ("凭证复核", "/ledger/historical", "核对原始凭证"),
}


def workflow_destinations(vouchers):
    return [{**row, "destination": WORKFLOW_DESTINATIONS.get(row["category"], ("凭证复核", "/ledger/historical", "核对原始凭证"))[0],
             "path": WORKFLOW_DESTINATIONS.get(row["category"], ("凭证复核", "/ledger/historical", "核对原始凭证"))[1],
             "evidence_needed": WORKFLOW_DESTINATIONS.get(row["category"], ("凭证复核", "/ledger/historical", "核对原始凭证"))[2]}
            for row in workflow_summary(vouchers)]


def tax_period_coverage(vouchers, reconciliations):
    periods = {}
    for voucher in vouchers:
        for line in voucher.lines:
            code = str(line.get("subject_code") or "")
            if not code.startswith(("2221", "5403")):
                continue
            row = periods.setdefault(voucher.period_ym, {"period": voucher.period_ym,
                "tax_lines": 0, "vouchers": set(), "subjects": set(), "debit": Decimal(0), "credit": Decimal(0)})
            row["tax_lines"] += 1
            row["vouchers"].add(voucher.id)
            row["subjects"].add(str(line.get("subject_name") or code))
            row["debit"] += Decimal(str(line.get("debit") or 0))
            row["credit"] += Decimal(str(line.get("credit") or 0))
    statuses = {}
    for recon in reconciliations:
        statuses.setdefault(recon.period_ym, []).append(recon.status)
    return [{**row, "vouchers": len(row["vouchers"]), "subjects": sorted(row["subjects"]),
             "debit": str(row["debit"]), "credit": str(row["credit"]),
             "reconciliation_statuses": sorted(statuses.get(period, []))}
            for period, row in sorted(periods.items(), reverse=True)]


@router.get("/tax-coverage")
def historical_tax_coverage(entity_id: int, _: CurrentUser = Depends(require_roles(*READ)),
                            db: Session = Depends(get_db)):
    vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
        HistoricalVoucher.period_ym < "2026-06")).all()
    reconciliations = db.scalars(select(TaxReconciliationPeriod).where(
        TaxReconciliationPeriod.entity_id == entity_id, TaxReconciliationPeriod.period_ym < "2026-06")).all()
    return tax_period_coverage(vouchers, reconciliations)


def tax_invoice_comparison(vouchers, invoices):
    """Compare issued invoice VAT with booked VAT without inferring deductible tax."""
    from collections import Counter
    periods = {}
    def group(period, direction):
        return periods.setdefault((period, direction), {"period": period, "direction": direction,
            "invoice_count": 0, "red_count": 0, "invoice_tax": Decimal(0), "booked_tax": Decimal(0),
            "tax_statuses": Counter(), "voucher_refs": set(), "invoice_ids": []})
    for inv in invoices:
        if inv.direction not in ("input", "output") or inv.currency_code != "CNY":
            continue
        row = group(inv.period_ym, inv.direction)
        row["invoice_count"] += 1
        row["red_count"] += int(inv.is_red)
        row["invoice_tax"] += Decimal(str(inv.tax_amount or 0))
        row["tax_statuses"][inv.tax_status] += 1
        row["invoice_ids"].append(inv.id)
    for voucher in vouchers:
        for n, line in enumerate(voucher.lines, 1):
            code = str(line.get("subject_code") or "")
            if code.startswith("222100101"):
                direction, sign = "input", 1
            elif code.startswith("222100105"):
                direction, sign = "output", -1
            else:
                continue
            row = group(voucher.period_ym, direction)
            row["booked_tax"] += sign * (Decimal(str(line.get("debit") or 0)) -
                                         Decimal(str(line.get("credit") or 0)))
            row["voucher_refs"].add(f"{voucher.voucher_no}/{n}")
    result = []
    for row in periods.values():
        difference = row["invoice_tax"] - row["booked_tax"]
        result.append({**row, "invoice_tax": str(row["invoice_tax"]), "booked_tax": str(row["booked_tax"]),
            "difference": str(difference), "tax_statuses": dict(row["tax_statuses"]),
            "voucher_refs": sorted(row["voucher_refs"]),
            "status": "金额相同" if difference == 0 else "需核对期间及抵扣依据"})
    return sorted(result, key=lambda r: (r["period"], r["direction"]), reverse=True)


@router.get("/tax-invoice-comparison")
def historical_tax_invoice_comparison(entity_id: int, _: CurrentUser = Depends(require_roles(*READ)),
                                      db: Session = Depends(get_db)):
    vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
        HistoricalVoucher.period_ym < "2026-06")).all()
    invoices = db.scalars(select(Invoice).where(Invoice.entity_id == entity_id,
        Invoice.period_ym < "2026-06", Invoice.currency_code == "CNY")).all()
    rows = tax_invoice_comparison(vouchers, invoices)
    return {"total": len(rows), "rows": rows, "posting_allowed": False}


@router.get("/monthly-coverage")
def historical_monthly_coverage(entity_id: int, _: CurrentUser = Depends(require_roles(*READ)),
                                 db: Session = Depends(get_db)):
    """Count records by period; counts alone do not establish document linkage."""
    sources = {
        "历史凭证": HistoricalVoucher,
        "进项发票": Invoice,
        "银行流水": BankTransaction,
        "采购入库": GoodsReceipt,
        "税务对账": TaxReconciliationPeriod,
    }
    periods = {}
    for label, model in sources.items():
        stmt = select(model.period_ym, func.count()).where(model.entity_id == entity_id,
            model.period_ym < "2026-06")
        if model is Invoice:
            stmt = stmt.where(Invoice.direction == "input")
        for period, count in db.execute(stmt.group_by(model.period_ym)):
            periods.setdefault(period, {})[label] = count
    for period, count in db.execute(select(Invoice.period_ym, func.count()).where(
            Invoice.entity_id == entity_id, Invoice.direction == "output",
            Invoice.period_ym < "2026-06").group_by(Invoice.period_ym)):
        periods.setdefault(period, {})["销项发票"] = count
    order_period = func.to_char(SalesOrderLedger.order_date, "YYYY-MM")
    for period, count in db.execute(select(order_period, func.count()).where(
            SalesOrderLedger.entity_id == entity_id, SalesOrderLedger.order_date < date(2026, 6, 1))
            .group_by(order_period)):
        periods.setdefault(period, {})["销售单"] = count
    labels = [*sources, "销项发票", "销售单"]
    return [{"period": period, **{label: counts.get(label, 0) for label in labels}}
            for period, counts in sorted(periods.items(), reverse=True)]


def asset_payroll_category(code, name):
    if code.startswith(("1601", "1602", "1603", "1701", "1702")):
        return "资产"
    if code.startswith("2211") or (code.startswith(("5601", "5602", "5401", "1221", "2241"))
            and any(word in name for word in ("工资", "薪酬", "社保", "公积金", "工会经费"))):
        return "职工薪酬"
    return None


def asset_payroll_balances(periods):
    rows = []
    for period in periods:
        for item in period.rows:
            code = str(item.get("科目编码") or "")
            category = asset_payroll_category(code, str(item.get("科目名称") or ""))
            if not category:
                continue
            rows.append({"period": period.period_ym, "category": category, "code": code,
                "name": item.get("科目名称", ""), **{key: item.get(key, "0") for key in (
                    "期初余额-借方", "期初余额-贷方", "本期发生-借方", "本期发生-贷方", "期末余额-借方", "期末余额-贷方")}})
    return sorted(rows, key=lambda r: (r["period"], r["code"]), reverse=True)


def asset_payroll_reconciliation(periods, vouchers):
    """Compare source balances with voucher movements, preserving source references."""
    def money(value):
        return Decimal(str(value or 0).replace(",", ""))
    movements = defaultdict(list)
    for voucher in vouchers:
        for n, line in enumerate(voucher.lines, 1):
            movements[voucher.period_ym].append((voucher, n, line))
    result = asset_payroll_balances(periods)
    for row in result:
        code = row["code"]
        matched = [(v, n, l) for v, n, l in movements[row["period"]]
                   if str(l.get("subject_code") or "").startswith(code)]
        debit = sum((money(l.get("debit")) for _, _, l in matched), Decimal(0))
        credit = sum((money(l.get("credit")) for _, _, l in matched), Decimal(0))
        opening = money(row["期初余额-借方"]) - money(row["期初余额-贷方"])
        closing = money(row["期末余额-借方"]) - money(row["期末余额-贷方"])
        difference = (debit - money(row["本期发生-借方"]), credit - money(row["本期发生-贷方"]))
        row.update(voucher_debit=str(debit), voucher_credit=str(credit),
            debit_difference=str(difference[0]), credit_difference=str(difference[1]),
            balance_difference=str(opening + debit - credit - closing),
            status="一致" if difference == (0, 0) and opening + debit - credit == closing else "有差异",
            references=[{"voucher_no": v.voucher_no, "line_no": n,
                         "subject_code": l.get("subject_code")} for v, n, l in matched])
    return result


@router.get("/asset-payroll-balances")
def historical_asset_payroll(entity_id: int, category: str | None = None, offset: int = Query(0, ge=0),
                             limit: int = Query(50, ge=1, le=200),
                             _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    periods = db.scalars(select(HistoricalTrialBalance).where(HistoricalTrialBalance.entity_id == entity_id,
        HistoricalTrialBalance.period_ym < "2026-06")).all()
    vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
        HistoricalVoucher.period_ym < "2026-06")).all()
    rows = asset_payroll_reconciliation(periods, vouchers)
    if category:
        rows = [r for r in rows if r["category"] == category]
    return {"total": len(rows), "rows": rows[offset:offset+limit]}


def gap_matrix(vouchers, operational_counts):
    """Compare historical evidence with record availability, without claiming linkage."""
    related = {
        "收入核算": ("销售单", "销项发票"),
        "存货核算": ("采购入库",),
        "销售成本结转": ("采购入库", "销售单"),
        "成本核算": ("采购入库", "销售单"),
        "费用核算": ("进项发票",),
        "资金收付": ("银行流水",),
        "往来核算": (),
        "税费核算": ("税务对账",),
        "职工薪酬": (),
        "资产折旧": (),
        "资产核算": (),
        "期末损益结转": (),
        "权益核算": (),
    }
    result = []
    for row in workflow_destinations(vouchers):
        labels = related.get(row["category"], ())
        counts = {label: operational_counts.get(label, 0) for label in labels}
        result.append({**row, "record_counts": counts,
            "coverage": "有记录，关联待核" if any(counts.values()) else
                        "未发现对应记录" if labels else "需专项核对"})
    return result


@router.get("/gap-matrix")
def historical_gap_matrix(entity_id: int, _: CurrentUser = Depends(require_roles(*READ)),
                          db: Session = Depends(get_db)):
    vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
        HistoricalVoucher.period_ym < "2026-06")).all()
    monthly = historical_monthly_coverage(entity_id, _, db)
    counts = {}
    for row in monthly:
        for key, value in row.items():
            if key != "period":
                counts[key] = counts.get(key, 0) + value
    return {"scope": "2026-05", "record_counts": counts, "rows": gap_matrix(vouchers, counts)}


def invoice_numbers_in_memo(memo):
    """Extract complete numeric references, never substrings of longer numbers."""
    return set(re.findall(r"(?<![0-9])[0-9]{8,32}(?![0-9])", str(memo or "")))


def business_attribution_review(vouchers, invoice_rows):
    """Keep direct invoice references separate from voucher-level context."""
    by_number = defaultdict(list)
    for invoice in invoice_rows:
        by_number[str(invoice["number"])].append(invoice)
    result = []
    for voucher in vouchers:
        references = []
        for line in voucher.lines:
            references.append([invoice for number in sorted(invoice_numbers_in_memo(line.get("memo")))
                               for invoice in by_number.get(number, [])])
        context_ids = sorted({i["invoice_id"] for refs in references for i in refs})
        for n, (line, refs) in enumerate(zip(voucher.lines, references), 1):
            businesses = sorted({b for invoice in refs for b in invoice.get("businesses", [])})
            complete = bool(refs) and all(i.get("allocation") == "完整" for i in refs)
            status = ("直接引用单一业务" if complete and len(businesses) == 1 else
                      "直接引用涉及多个业务" if complete and len(businesses) > 1 else
                      "引用发票分配待核" if refs else
                      "仅凭证内有发票引用" if context_ids else "缺少直接业务依据")
            result.append({"voucher_id":voucher.id,"period":voucher.period_ym,"voucher_no":voucher.voucher_no,
                "line_no":n,"subject_code":line.get("subject_code"),"memo":line.get("memo"),
                "category":classify_workflow(line),"status":status,"business_candidates":businesses,
                "direct_invoice_ids":sorted({i["invoice_id"] for i in refs}),
                "invoice_evidence":[{"invoice_id":i["invoice_id"],"number":i["number"],
                    "direction":i.get("direction"),"category":i.get("category"),
                    "total":i.get("total"),"allocation":i.get("allocation"),
                    "classification":i.get("classification"),"businesses":i.get("businesses",[])}
                    for i in refs],
                "voucher_invoice_ids":context_ids,"posting_allowed":False})
    return result


@router.get("/business-attribution-review")
def historical_business_attribution(entity_id: int, status: str | None = None,
        offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
        _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    from collections import Counter
    from .historical_invoice_categories import coverage_rows
    vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
        HistoricalVoucher.period_ym < "2026-06").order_by(
            HistoricalVoucher.period_ym.desc(), HistoricalVoucher.id.desc())).all()
    rows = business_attribution_review(vouchers, coverage_rows(db, entity_id))
    summary = dict(Counter(r["status"] for r in rows))
    if status:
        rows = [r for r in rows if r["status"] == status]
    return {"total":len(rows),"summary":summary,"rows":rows[offset:offset+limit],"posting_allowed":False}


def bank_line_candidates(line, period, transactions):
    """Match account, period, currency, direction and amount; never confirm a claim."""
    code = str(line.get("subject_code") or "")
    if not code.startswith("1002"):
        return []
    amount = Decimal(str(line.get("debit") or 0)) - Decimal(str(line.get("credit") or 0))
    if not amount:
        return []
    direction = "in" if amount > 0 else "out"
    return [t.id for t, account_code in transactions.get((period, direction, abs(amount)), [])
            if account_code and code.startswith(account_code)]


def bank_movement_review(vouchers, transactions):
    """Evaluate matches in both directions across all historical bank lines."""
    from collections import defaultdict
    rows, usage = [], defaultdict(int)
    for voucher in vouchers:
        for n, line in enumerate(voucher.lines, 1):
            if not str(line.get("subject_code") or "").startswith("1002"):
                continue
            ids = bank_line_candidates(line, voucher.period_ym, transactions)
            for tx_id in ids:
                usage[tx_id] += 1
            rows.append({"voucher_id": voucher.id, "period": voucher.period_ym,
                "period_ym": voucher.period_ym, "voucher_date": str(voucher.voucher_date),
                "voucher_no": voucher.voucher_no, "line_no": n,
                "account_code": str(line.get("subject_code") or ""),
                "account_name": str(line.get("subject_name") or ""),
                "memo": str(line.get("memo") or ""), "debit": str(line.get("debit") or 0),
                "credit": str(line.get("credit") or 0), "candidate_transaction_ids": ids})
    by_id = {t.id: t for group in transactions.values() for t, _ in group}
    for row in rows:
        ids = row["candidate_transaction_ids"]
        if not ids:
            status = "无候选"
        elif len(ids) > 1 or usage[ids[0]] > 1:
            status = "存在歧义"
        elif by_id[ids[0]].claim_status != "unclaimed":
            status = "流水已有处理状态"
        else:
            status = "双向唯一候选"
        row["status"] = status
        row["transactions"] = [{"id": i, "date": str(by_id[i].tx_date),
            "summary": by_id[i].raw_summary, "counterparty": by_id[i].counterparty_raw,
            "claim_status": by_id[i].claim_status} for i in ids]
        row["posting_allowed"] = False
    return rows


def load_bank_movement_review(db, entity_id, through="2026-05", only_period=None):
    from collections import defaultdict
    from app.modules.treasury.models import BankAccount
    voucher_period = (HistoricalVoucher.period_ym == only_period if only_period else HistoricalVoucher.period_ym <= through)
    tx_period = (BankTransaction.period_ym == only_period if only_period else BankTransaction.period_ym <= through)
    vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
        voucher_period).order_by(
            HistoricalVoucher.period_ym.desc(), HistoricalVoucher.id.desc())).all()
    transactions = defaultdict(list)
    for tx, code in db.execute(select(BankTransaction, Account.code)
            .join(BankAccount, BankAccount.id == BankTransaction.bank_account_id)
            .join(Account, Account.id == BankAccount.gl_account_id)
            .where(BankTransaction.entity_id == entity_id, tx_period,
                   BankTransaction.currency_code == "CNY")):
        transactions[(tx.period_ym, tx.direction, tx.amount)].append((tx, code))
    return bank_movement_review(vouchers, transactions)


def document_reference_pattern(documents):
    numbers = sorted((n for n in documents if len(n) >= 6), key=len, reverse=True)
    return re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(map(re.escape, numbers)) +
                      r")(?![A-Za-z0-9])", re.IGNORECASE) if numbers else None


def explicit_document_references(memo, documents, pattern=None):
    """Match complete document identifiers, preserving ambiguous references."""
    pattern = pattern or document_reference_pattern(documents)
    if pattern is None:
        return {}
    lookup = defaultdict(list)
    for number, records in documents.items():
        lookup[number.casefold()].extend(records)
    return {m.group(): lookup[m.group().casefold()] for m in pattern.finditer(str(memo or ""))}


def load_operational_reference_review(db, entity_id):
    from collections import defaultdict
    from app.modules.coffee.models import PurchaseSource
    documents = defaultdict(list)
    for source in db.scalars(select(PurchaseSource).where(PurchaseSource.entity_id == entity_id)):
        if source.order_date and source.order_date >= date(2026, 6, 1):
            continue
        documents[source.platform_order_no].append({"kind": "采购来源", "id": source.id,
            "number": source.platform_order_no, "status": source.platform_code})
    for receipt in db.scalars(select(GoodsReceipt).where(GoodsReceipt.entity_id == entity_id,
            GoodsReceipt.receipt_date < date(2026, 6, 1))):
        for number in {receipt.receipt_no, receipt.erp_receipt_no} - {None, ""}:
            documents[number].append({"kind": "采购入库", "id": receipt.id,
                "number": receipt.receipt_no, "status": receipt.status})
    for order in db.scalars(select(SalesOrderLedger).where(SalesOrderLedger.entity_id == entity_id,
            SalesOrderLedger.order_date < date(2026, 6, 1))):
        documents[order.order_no].append({"kind": "销售单", "id": order.id,
            "number": order.order_no, "status": order.dispatch_status})
    pattern = document_reference_pattern(documents)
    lookup = defaultdict(list)
    for number, records in documents.items():
        lookup[number.casefold()].extend(records)
    vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
        HistoricalVoucher.period_ym < "2026-06").order_by(
            HistoricalVoucher.period_ym.desc(), HistoricalVoucher.id.desc()))
    rows = []
    for voucher in vouchers:
        for n, line in enumerate(voucher.lines, 1):
            refs = {m.group(): lookup[m.group().casefold()] for m in
                    pattern.finditer(str(line.get("memo") or ""))} if pattern else {}
            for number, records in refs.items():
                rows.append({"voucher_id": voucher.id, "period": voucher.period_ym,
                    "voucher_no": voucher.voucher_no, "line_no": n, "memo": line.get("memo"),
                    "subject_code": line.get("subject_code"), "reference": number,
                    "documents": records, "status": "明确单号候选" if len(records) == 1 else "单号有歧义",
                    "posting_allowed": False})
    return rows


@router.get("/operational-references")
def historical_operational_references(entity_id: int, offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200), _: CurrentUser = Depends(require_roles(*READ)),
        db: Session = Depends(get_db)):
    from collections import Counter
    rows = load_operational_reference_review(db, entity_id)
    return {"total": len(rows), "summary": dict(Counter(r["status"] for r in rows)),
            "rows": rows[offset:offset+limit], "posting_allowed": False}


def reconstruction_drafts(vouchers, subjects=None, masters=None):
    """Build non-posting, source-traceable drafts for each accounting workflow."""
    from .historical_auxiliary import resolve_auxiliary
    result = []
    for voucher in vouchers:
        groups = {}
        for n, line in enumerate(voucher.lines, 1):
            category = classify_workflow(line)
            destination, path, needed = WORKFLOW_DESTINATIONS.get(category,
                ("凭证复核", "/ledger/historical", "核对原始凭证"))
            group = groups.setdefault(category, {"source_key": voucher.source_key, "voucher_id": voucher.id,
                "period": voucher.period_ym, "voucher_no": voucher.voucher_no, "category": category,
                "destination": destination, "path": path, "evidence_needed": needed,
                "status": "待核实", "posting_allowed": False, "lines": []})
            raw_id, _, kind, master = resolve_auxiliary(line, subjects or {}, masters or {})
            group["lines"].append({"line_no": n, "subject_code": str(line.get("subject_code") or ""),
                "subject_name": str(line.get("subject_name") or ""), "memo": str(line.get("memo") or ""),
                "debit": str(line.get("debit") or 0), "credit": str(line.get("credit") or 0),
                "memo_numbers": sorted(invoice_numbers_in_memo(line.get("memo"))),
                "auxiliary": {"source_id": raw_id, "type": kind, "master": master} if raw_id not in ("", "0") else None})
        result.extend(groups.values())
    return result


def audit_reconstruction_drafts(vouchers, drafts):
    """Verify each source line appears exactly once with unchanged accounting facts."""
    expected = {(v.source_key, n): line for v in vouchers for n, line in enumerate(v.lines, 1)}
    seen, issues = set(), []
    for draft in drafts:
        for line in draft["lines"]:
            key = (draft["source_key"], line["line_no"])
            source = expected.get(key)
            if key in seen:
                issues.append({"source_key": key[0], "line_no": key[1], "reason": "重复分录"})
            seen.add(key)
            if source is None:
                issues.append({"source_key": key[0], "line_no": key[1], "reason": "来源不存在"})
            elif (line["subject_code"] != str(source.get("subject_code") or "") or
                  line["memo"] != str(source.get("memo") or "") or
                  any(Decimal(str(line[k])) != Decimal(str(source.get(k) or 0)) for k in ("debit", "credit")) or
                  draft["category"] != classify_workflow(source)):
                issues.append({"source_key": key[0], "line_no": key[1], "reason": "科目、摘要、金额或分类变化"})
    for key in expected.keys() - seen:
        issues.append({"source_key": key[0], "line_no": key[1], "reason": "缺少分录"})
    return {"source_vouchers": len(vouchers), "source_lines": len(expected), "drafts": len(drafts),
            "draft_lines": sum(len(d["lines"]) for d in drafts), "issue_count": len(issues), "issues": issues}


def load_reconstruction_drafts(db, entity_id, category=None):
    vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
        HistoricalVoucher.period_ym < "2026-06").order_by(HistoricalVoucher.period_ym.desc(),
        HistoricalVoucher.id.desc())).all()
    exists = db.scalar(text("SELECT to_regclass('public.historical_auxiliary_snapshots')"))
    snapshot = db.scalar(select(HistoricalAuxiliary).where(HistoricalAuxiliary.entity_id == entity_id)) if exists else None
    drafts = reconstruction_drafts(vouchers, snapshot.subjects if snapshot else {}, snapshot.masters if snapshot else {})
    if category:
        drafts = [d for d in drafts if d["category"] == category]
    return drafts


@router.get("/reconstruction-drafts")
def historical_reconstruction_drafts(entity_id: int, category: str | None = None,
        offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
        _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    drafts = load_reconstruction_drafts(db, entity_id, category)
    return {"total": len(drafts), "rows": drafts[offset:offset + limit]}


@router.get("/reconstruction-drafts/export")
def export_reconstruction_drafts(entity_id: int, category: str | None = None,
        _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    from fastapi.responses import JSONResponse
    drafts = load_reconstruction_drafts(db, entity_id, category)
    return JSONResponse(content={"entity_id": entity_id, "through": "2026-05",
        "posting_allowed": False, "drafts": drafts},
        headers={"Content-Disposition": 'attachment; filename="historical-reconstruction-drafts.json"'})


@router.get("/reconstruction-drafts/audit")
def historical_reconstruction_audit(entity_id: int,
        _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
        HistoricalVoucher.period_ym < "2026-06")).all()
    return audit_reconstruction_drafts(vouchers, reconstruction_drafts(vouchers))


@router.get("/reconstruction-review")
def reconstruction_review(entity_id: int, only_unresolved: bool = False,
                          offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
                          _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    """Voucher-level evidence review. References do not create operational documents."""
    from .historical_invoice_categories import HistoricalInvoiceCategory, INVOICE_DESTINATIONS
    vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
        HistoricalVoucher.period_ym < "2026-06").order_by(HistoricalVoucher.period_ym.desc(),
        HistoricalVoucher.id.desc())).all()
    numbers = {number for voucher in vouchers for line in voucher.lines
               for number in invoice_numbers_in_memo(line.get("memo"))}
    invoices = {}
    if numbers:
        for inv, category in db.execute(select(Invoice, HistoricalInvoiceCategory.category)
                .outerjoin(HistoricalInvoiceCategory, HistoricalInvoiceCategory.invoice_id == Invoice.id)
                .where(Invoice.entity_id == entity_id, Invoice.invoice_no.in_(numbers))):
            invoices.setdefault(inv.invoice_no, []).append((inv, category))
    from collections import defaultdict
    from app.modules.treasury.models import BankAccount
    transactions = defaultdict(list)
    for transaction, account_code in db.execute(select(BankTransaction, Account.code)
            .join(BankAccount, BankAccount.id == BankTransaction.bank_account_id)
            .join(Account, Account.id == BankAccount.gl_account_id)
            .where(BankTransaction.entity_id == entity_id, BankTransaction.period_ym < "2026-06",
                   BankTransaction.currency_code == "CNY")):
        transactions[(transaction.period_ym, transaction.direction, transaction.amount)].append((transaction, account_code))
    rows = []
    for voucher in vouchers:
        refs = []
        for number in sorted({n for line in voucher.lines for n in invoice_numbers_in_memo(line.get("memo"))}):
            for inv, category in invoices.get(number, []):
                destination = INVOICE_DESTINATIONS.get(category, ("发票复核", "", ""))[0]
                refs.append({"invoice_id": inv.id, "number": number, "category": category,
                    "destination": destination, "direction": inv.direction})
        workflows = sorted({classify_workflow(line) for line in voucher.lines})
        bank_candidates = [{"line_no": n, "transaction_ids": bank_line_candidates(line, voucher.period_ym, transactions)}
                           for n, line in enumerate(voucher.lines, 1)
                           if str(line.get("subject_code") or "").startswith("1002")]
        unresolved = not refs or any(not r["category"] for r in refs)
        if only_unresolved and not unresolved:
            continue
        rows.append({"voucher_id": voucher.id, "period": voucher.period_ym, "voucher_no": voucher.voucher_no,
            "workflows": workflows, "invoice_references": refs, "bank_candidates": bank_candidates, "needs_review": unresolved,
            "status": "未找到发票引用，需核对其他来源" if not refs else
                      "引用发票缺少分类" if unresolved else "有发票引用，业务关联待核"})
    return {"total": len(rows), "rows": rows[offset:offset + limit]}


@router.get("/auxiliary")
def historical_auxiliary_details(entity_id: int, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
                                _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    rows = auxiliary_rows(db, entity_id)
    return {"total": len(rows), "resolved": sum(r["resolved"] for r in rows), "rows": rows[offset:offset+limit]}


@router.post("/auxiliary/preview")
async def preview_auxiliary(entity_id: int = Form(...), file: UploadFile = File(...),
        _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    from app.modules.foundation.models import Entity
    from app.modules.evidence.router import read_evidence_upload
    from app.core.errors import AppError
    entity = db.get(Entity, entity_id)
    if not entity:
        raise AppError("ENTITY_NOT_FOUND", "主体不存在", status_code=404)
    subjects, masters, digest = parse_auxiliary(await read_evidence_upload(file), entity.name)
    rows = auxiliary_rows(db, entity_id, subjects, masters)
    from .historical_auxiliary import historical_party_proposals
    from app.modules.foundation.models import Party
    parties = db.scalars(select(Party)).all()
    proposals = historical_party_proposals(rows, parties, entity_id)
    return {"total": len(rows), "resolved": sum(r["resolved"] for r in rows), "sha256": digest,
            "party_proposals": proposals}


@router.post("/auxiliary/parties")
async def import_auxiliary_parties(entity_id: int = Form(...), file: UploadFile = File(...),
        sha256: str = Form(...), selected_keys: str = Form(...), confirm: bool = Form(False),
        actor: CurrentUser = Depends(require_roles(*WRITE)), db: Session = Depends(get_db)):
    from app.modules.foundation.models import Entity, Party
    from app.modules.foundation.schemas import PartyCreateRequest
    from app.modules.foundation.service import create_party
    from app.modules.evidence.router import read_evidence_upload
    from app.core.errors import AppError
    from .historical_auxiliary import historical_party_proposals
    import json
    if not confirm:
        raise AppError("CONFIRM_REQUIRED", "请先确认要创建的往来档案", status_code=422)
    entity = db.get(Entity, entity_id)
    if not entity or not entity.is_active:
        raise AppError("ENTITY_NOT_FOUND", "主体不存在或已停用", status_code=404)
    subjects, masters, digest = parse_auxiliary(await read_evidence_upload(file), entity.name)
    if digest != sha256:
        raise AppError("AUXILIARY_CONFLICT", "预览文件已变化，请重新核对", status_code=409)
    try:
        keys = json.loads(selected_keys)
        if not isinstance(keys, list) or not keys or any(not isinstance(k, str) for k in keys):
            raise ValueError()
    except (ValueError, TypeError) as exc:
        raise AppError("INVALID_SELECTION", "请选择有效的往来档案", status_code=422) from exc
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"historical-parties:{entity_id}", 0))))
    rows = auxiliary_rows(db, entity_id, subjects, masters)
    proposals = historical_party_proposals(rows, db.scalars(select(Party)).all(), entity_id)
    selected = [p for p in proposals if p["key"] in set(keys)]
    if len(selected) != len(set(keys)) or any(p["status"] != "可创建" for p in selected):
        raise AppError("PARTY_CONFLICT", "所选档案已变化或存在冲突，请重新预览", status_code=409)
    created = []
    for p in selected:
        req = PartyCreateRequest(entity_id=entity_id, code=p["code"], name=p["name"],
                                 party_roles=[p["role"]], tax_id=p["tax_id"] or None)
        created.append(create_party(db, req, actor, commit=False).id)
    db.commit()
    # create_party(commit=False) skips its own invalidation; drop the cached
    # party list so /parties reflects the new records immediately.
    from app.core.cache import invalidate as invalidate_cache
    invalidate_cache("foundation:parties")
    return {"created": len(created), "party_ids": created}


@router.post("/auxiliary/import")
async def import_auxiliary(entity_id: int = Form(...), file: UploadFile = File(...),
        actor: CurrentUser = Depends(require_roles(*WRITE)),
        db: Session = Depends(get_db)):
    from app.modules.foundation.models import Entity
    from app.modules.foundation.service import write_audit_log
    from app.modules.evidence.router import get_storage, read_evidence_upload
    from app.modules.evidence import service as evidence
    from app.core.config import get_settings
    from app.core.deployment_targets import raw_archive_ready
    from app.core.errors import AppError
    storage = get_storage()
    if storage.backend_name != "r2" or not raw_archive_ready(get_settings()):
        raise AppError("ARCHIVE_REQUIRED", "请先启用原件归档", status_code=409)
    entity = db.get(Entity, entity_id)
    if not entity or not entity.is_active:
        raise AppError("ENTITY_NOT_FOUND", "主体不存在或已停用", status_code=404)
    data = await read_evidence_upload(file)
    subjects, masters, digest = parse_auxiliary(data, entity.name)
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"historical-auxiliary:{entity_id}", 0))))
    existing = db.scalar(select(HistoricalAuxiliary).where(HistoricalAuxiliary.entity_id == entity_id))
    if existing:
        if existing.source_sha256 != digest:
            raise AppError("AUXILIARY_CONFLICT", "已有不同的辅助核算快照", status_code=409)
        return {"imported": False}
    ef, _ = evidence.archive_evidence_file(db, storage, data=data, filename=file.filename or "auxiliary.json",
        content_type="application/json", file_category="lemon_historical_auxiliary", entity_id=entity_id, actor=actor, commit=False)
    if ef.entity_id != entity_id or ef.file_category != "lemon_historical_auxiliary":
        raise AppError("ARCHIVE_CONFLICT", "原件已归档至其他分类或主体", status_code=409)
    db.add(HistoricalAuxiliary(entity_id=entity_id, subjects=subjects, masters=masters, source_sha256=digest))
    write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username, action="historical.auxiliary.import",
        resource_type="entity", resource_id=entity_id, ip_address=actor.ip_address)
    db.commit()
    return {"imported": True}


def classify_line(line: dict) -> tuple[str, str]:
    code = str(line.get("subject_code") or "").strip()
    for prefix, group, label in RULES:
        if code.startswith(prefix):
            name = str(line.get("subject_name") or "")
            # Preserve the source subaccount rather than guessing business projects.
            return group, name or label
    return "待分类", str(line.get("subject_name") or code or "未知科目")


def normalized_subject(name, code):
    name = str(name or "").strip()
    if code and name.startswith(code):
        name = name[len(code):]
    return re.sub(r"[\s－—-]+", "", name)


def classify_workflow(line: dict) -> str:
    """Classify the accounting event; do not infer a project from a subject alone."""
    code = str(line.get("subject_code") or "").strip()
    memo = str(line.get("memo") or "")
    if any(s in memo for s in ("结转损益", "转收入", "转费用", "结转本年利润")):
        return "期末损益结转"
    if "结转销售成本" in memo:
        return "销售成本结转"
    if "折旧" in memo or code.startswith("1602"):
        return "资产折旧"
    if any(s in memo for s in ("计提工资", "计提社保", "计提公积金", "计提工会经费")) or code.startswith("2211"):
        return "职工薪酬"
    if code.startswith(("2221", "5403")):
        return "税费核算"
    if code.startswith(("1001", "1002", "1012")):
        return "资金收付"
    if code.startswith(("1405", "1403", "1411", "1401")):
        return "存货核算"
    if code.startswith(("5001", "5051", "5301")):
        return "收入核算"
    if code.startswith(("5401", "5402")):
        return "成本核算"
    if code.startswith(("5601", "5602", "5603")):
        return "费用核算"
    if code.startswith(("1122", "1123", "1221", "2202", "2203", "2241")):
        return "往来核算"
    if code.startswith(("1601", "1603")):
        return "资产核算"
    if code.startswith(("3001", "3101", "3103", "3104")):
        return "权益核算"
    return "待人工分类"


def workflow_summary(vouchers):
    groups = {}
    for voucher in vouchers:
        for n, line in enumerate(voucher.lines, 1):
            purpose = classify_workflow(line)
            row = groups.setdefault(purpose, {"category": purpose, "lines": 0, "vouchers": set(),
                "debit": Decimal(0), "credit": Decimal(0)})
            row["lines"] += 1
            row["vouchers"].add(voucher.id)
            row["debit"] += Decimal(str(line.get("debit") or 0))
            row["credit"] += Decimal(str(line.get("credit") or 0))
    return [{**r, "vouchers": len(r["vouchers"]), "debit": str(r["debit"]), "credit": str(r["credit"])}
            for r in sorted(groups.values(), key=lambda r: r["category"])]


def summarize(vouchers, accounts=None):
    groups = {}
    vouchers_seen = set()
    lines_seen = 0
    for voucher in vouchers:
        vouchers_seen.add(voucher.id)
        for line in voucher.lines:
            lines_seen += 1
            group, label = classify_line(line)
            key = (group, label)
            code = str(line.get("subject_code") or "").strip()
            account = (accounts or {}).get(code)
            matched = bool(account and account.is_active and
                normalized_subject(label, code) == normalized_subject(account.name, code))
            row = groups.setdefault(key, {"group": group, "category": label, "subject_code": code,
                "local_account": {"id": account.id, "code": account.code, "name": account.name} if matched else None,
                "debit": Decimal(0), "credit": Decimal(0), "lines": 0, "vouchers": set()})
            row["debit"] += Decimal(str(line.get("debit") or 0))
            row["credit"] += Decimal(str(line.get("credit") or 0))
            row["lines"] += 1
            row["vouchers"].add(voucher.id)
    rows = [{**r, "debit": str(r["debit"]), "credit": str(r["credit"]),
             "vouchers": len(r["vouchers"])} for r in groups.values()]
    return {"vouchers": len(vouchers_seen), "lines": lines_seen,
            "categories": sorted(rows, key=lambda r: (r["group"], r["category"]))}


@router.get("/classification")
def historical_classification(entity_id: int, start: str = Query("1900-01", pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
                              end: str = Query("2026-05", pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
                              _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    from app.core.errors import AppError
    if start > end:
        raise AppError("PERIOD_INVALID", "开始期间不能晚于结束期间", status_code=422)
    rows = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
        HistoricalVoucher.period_ym >= start, HistoricalVoucher.period_ym <= end)).all()
    accounts = {a.code: a for a in db.scalars(select(Account).where(Account.is_active.is_(True)))}
    return {**summarize(rows, accounts), "workflow_categories": workflow_destinations(rows)}


@router.get("/workflow-details")
def workflow_details(entity_id: int, category: str, offset: int = Query(0, ge=0),
                     limit: int = Query(50, ge=1, le=200),
                     _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
        HistoricalVoucher.period_ym < "2026-06").order_by(HistoricalVoucher.period_ym.desc(), HistoricalVoucher.id.desc())).all()
    rows = []
    for voucher in vouchers:
        for n, line in enumerate(voucher.lines, 1):
            if classify_workflow(line) == category:
                rows.append({"voucher_id": voucher.id, "period": voucher.period_ym, "voucher_no": voucher.voucher_no,
                    "line_no": n, "memo": line.get("memo", ""), "subject_code": line.get("subject_code", ""),
                    "subject_name": line.get("subject_name", ""), "debit": line.get("debit", "0"),
                    "credit": line.get("credit", "0")})
    return {"total": len(rows), "rows": rows[offset:offset + limit]}


@router.get("/classification/details")
def classification_details(entity_id: int, group: str, category: str,
                           start: str = "1900-01", end: str = "2026-05",
                           offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
                           _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    from app.core.errors import AppError
    import re
    if not all(re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", x) for x in (start, end)) or start > end:
        raise AppError("PERIOD_INVALID", "期间范围无效", status_code=422)
    vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
        HistoricalVoucher.period_ym >= start, HistoricalVoucher.period_ym <= end)
        .order_by(HistoricalVoucher.period_ym, HistoricalVoucher.id)).all()
    matches = []
    for voucher in vouchers:
        for n, line in enumerate(voucher.lines, 1):
            if classify_line(line) == (group, category):
                matches.append({"voucher_id": voucher.id, "period": voucher.period_ym,
                    "voucher_no": voucher.voucher_no, "line_no": n, "memo": line.get("memo", ""),
                    "subject_code": line.get("subject_code", ""), "debit": line.get("debit", "0"),
                    "credit": line.get("credit", "0")})
    return {"total": len(matches), "rows": matches[offset:offset + limit]}


@router.get("/bank-movements")
def historical_bank_movements(entity_id: int, account_code: str | None = None,
        offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
        _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    """Bank-account journal lines from Lemon vouchers, without creating bank statements."""
    from collections import Counter
    rows = load_bank_movement_review(db, entity_id)
    if account_code:
        rows = [r for r in rows if r["account_code"] == account_code]
    return {"total": len(rows), "summary": dict(Counter(r["status"] for r in rows)),
            "rows": rows[offset:offset+limit], "posting_allowed": False}

def bank_subject_proposal(candidates, vouchers):
    """Preserve full voucher context; only a unique match can suggest counterpart subjects."""
    result = []
    for row in candidates:
        voucher = vouchers[row["voucher_id"]]
        bank_index = row["line_no"] - 1
        counterparts = []
        evidence = None
        if row["status"] in {"双向唯一候选", "流水已有处理状态"}:
            bank_line = voucher.lines[bank_index]
            debit = Decimal(str(bank_line.get("debit") or 0))
            credit = Decimal(str(bank_line.get("credit") or 0))
            other = []
            for n, line in enumerate(voucher.lines):
                if n == bank_index:
                    continue
                d = Decimal(str(line.get("debit") or 0))
                c = Decimal(str(line.get("credit") or 0))
                if (debit and c) or (credit and d):
                    other.append(line)
            total = sum((Decimal(str(l.get("credit" if debit else "debit") or 0)) for l in other), Decimal(0))
            # A grouped voucher may contain unrelated counterpart lines.
            if total == debit + credit:
                counterparts = other
                evidence = "整张凭证对方金额一致"
            else:
                memo = str(bank_line.get('memo') or '').strip()
                if memo:
                    same_side = [l for l in voucher.lines if str(l.get('memo') or '').strip() == memo and
                        Decimal(str(l.get('debit' if debit else 'credit') or 0)) != 0]
                    matched = [l for l in other if str(l.get('memo') or '').strip() == memo]
                    matched_total = sum((Decimal(str(l.get('credit' if debit else 'debit') or 0))
                                         for l in matched), Decimal(0))
                    if len(same_side) == 1 and matched and matched_total == debit + credit:
                        counterparts = matched
                        evidence = "同摘要分录金额一致，待审核"
        result.append({**row, "voucher_lines": voucher.lines, "counterpart_lines": counterparts,
                       "counterpart_evidence":evidence})
    return result


@router.get("/bank/{transaction_id}/voucher-references")
def bank_voucher_references(transaction_id: int, _: CurrentUser = Depends(require_roles(*READ)),
                            db: Session = Depends(get_db)):
    from app.core.errors import AppError
    tx = db.get(BankTransaction, transaction_id)
    if not tx:
        raise AppError("BANK_NOT_FOUND", "银行流水不存在", status_code=404)
    candidates = [row for row in load_bank_movement_review(db, tx.entity_id, only_period=tx.period_ym)
                  if tx.id in row["candidate_transaction_ids"]]
    ids = {row["voucher_id"] for row in candidates}
    vouchers = {v.id:v for v in db.scalars(select(HistoricalVoucher).where(
        HistoricalVoucher.entity_id == tx.entity_id, HistoricalVoucher.id.in_(ids)))} if ids else {}
    return {"status": "存在歧义" if any(r["status"] == "存在歧义" for r in candidates)
            else "候选待复核" if candidates else "无候选",
            "references": bank_subject_proposal(candidates, vouchers)}


@router.get('/bank-subject-register')
def bank_subject_register(entity_id: int, period: str | None = Query(default=None, pattern=r'^\d{4}-(0[1-9]|1[0-2])$'),
        _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    """Batch, read-only counterpart proposals for manually imported bank transactions."""
    review = load_bank_movement_review(db, entity_id, through='9999-12', only_period=period)
    ids = {r['voucher_id'] for r in review if r['candidate_transaction_ids']}
    vouchers = {v.id:v for v in db.scalars(select(HistoricalVoucher).where(
        HistoricalVoucher.entity_id == entity_id, HistoricalVoucher.id.in_(ids)))} if ids else {}
    proposals = bank_subject_proposal([r for r in review if r['candidate_transaction_ids']], vouchers)
    from .models import JournalEntry
    posted = {source: jid for source, jid in db.execute(
        select(JournalEntry.source_id, JournalEntry.id).where(
            JournalEntry.entity_id == entity_id, JournalEntry.status == "posted",
            JournalEntry.idempotency_key.startswith("lemon_hist_v1:", autoescape=True),
            JournalEntry.source_id.in_([str(i) for i in ids])))}
    result = defaultdict(list)
    for r in proposals:
        for tx_id in r['candidate_transaction_ids']:
            verified = (r['status'] == '双向唯一候选' and r.get('counterpart_evidence')
                        and r['counterpart_lines'] and all(l.get('subject_code') for l in r['counterpart_lines']))
            result[tx_id].append({'posted_journal_id': posted.get(str(r['voucher_id'])) if verified else None,
                'status':r['status'], 'voucher_no':r['voucher_no'], 'period':r['period'],
                'evidence':r.get('counterpart_evidence'), 'bank_line_no':r['line_no'],
                'subjects':{str(l['subject_code']):str(l.get('subject_name') or '')
                            for l in r['counterpart_lines'] if l.get('subject_code')}})
    return {'rows':dict(result), 'posting_allowed':False}

def register_invoice_numbers(memo, known_numbers):
    """Short invoice numbers require an explicit invoice label and a unique document."""
    text = str(memo or "")
    numbers = invoice_numbers_in_memo(text)
    numbers.update(re.findall(r"(?:发票号码|发票号|票号)\s*[:：#]?\s*([0-9]{6,7})(?![0-9])", text))
    return {n for n in numbers if n in known_numbers}


def invoice_amount_party_index(vouchers):
    index = defaultdict(list)
    for voucher in vouchers:
        for n, line in enumerate(voucher.lines, 1):
            memo = str(line.get("memo") or "")
            for amount in {abs(Decimal(str(line.get("debit") or 0))),
                           abs(Decimal(str(line.get("credit") or 0)))} - {Decimal(0)}:
                index[(voucher.period_ym, amount)].append((voucher, n, line, memo))
    return index


def invoice_amount_party_candidates(inv, index):
    party = str(inv.counterparty_name or "").strip()
    if len(party) < 4:
        return []
    amounts = {abs(Decimal(str(inv.total_amount))), abs(Decimal(str(inv.amount_excl_tax)))} - {Decimal(0)}
    found = {}
    for amount in amounts:
        for voucher, n, line, memo in index.get((inv.issue_date.strftime("%Y-%m"), amount), []):
            if party not in memo:
                continue
            found[(voucher.id,n)] = {"voucher_id":voucher.id,"voucher_no":voucher.voucher_no,
                "period":voucher.period_ym,"line_no":n,"subject_code":line.get("subject_code"),
                "subject_name":line.get("subject_name"),"memo":memo,
                "evidence":"同期间、金额及对方名称","status":"候选待核实"}
    return list(found.values())


def document_subject_register(vouchers, invoices, bank_rows, transactions=()):
    """Build a source-level register without assigning unrelated lines in grouped vouchers."""
    by_number = defaultdict(list)
    for inv in invoices:
        by_number[inv.invoice_no].append(inv)
    links = defaultdict(list)
    for voucher in vouchers:
        for n, line in enumerate(voucher.lines, 1):
            for number in register_invoice_numbers(line.get("memo"), by_number):
                records = by_number.get(number, [])
                if len(records) != 1:
                    continue
                links[records[0].id].append({"voucher_id":voucher.id,"voucher_no":voucher.voucher_no,
                    "period":voucher.period_ym,"line_no":n,"code":line.get("subject_code"),
                    "name":line.get("subject_name"),"debit":str(line.get("debit") or 0),
                    "credit":str(line.get("credit") or 0),"memo":line.get("memo")})
    from .historical_invoice_categories import invoice_voucher_subjects
    voucher_lookup = {v.id:v for v in vouchers}
    amount_index = invoice_amount_party_index(vouchers)
    result = []
    for inv in invoices:
        rows = links[inv.id]
        expanded = []
        for vid in sorted({r["voucher_id"] for r in rows}):
            proposal = invoice_voucher_subjects(voucher_lookup[vid].lines, inv.invoice_no, inv.total_amount)
            expanded.append({"voucher_id":vid, **proposal})
        codes = sorted({str(line["subject_code"]) for proposal in expanded
                        for line in proposal["attributed_lines"] if line.get("subject_code")})
        result.append({"kind":"invoice","id":inv.id,"number":inv.invoice_no,
            "direction":inv.direction,"date":str(inv.issue_date),"total":str(inv.total_amount),
            "subjects":codes,
            "references":expanded,
            "amount_party_candidates":invoice_amount_party_candidates(inv, amount_index) if not rows else [],
            "status":"明确摘要引用待核实" if rows else "无明确引用"})
    bank_links = defaultdict(list)
    voucher_map = {v.id:v for v in vouchers}
    for row in bank_rows:
        for tid in row["candidate_transaction_ids"]:
            bank_links[tid].append(row)
    for tx in transactions:
        rows = bank_links.get(tx.id, [])
        proposals = bank_subject_proposal(rows, voucher_map)
        subjects = sorted({str(line.get("subject_code")) for r in proposals
                           for line in r["counterpart_lines"] if line.get("subject_code")})
        result.append({"kind":"bank","id":tx.id,"number":tx.source_key,
            "date":str(tx.tx_date),"direction":tx.direction,"total":str(tx.amount),
            "subjects":subjects,"references":[{k:v for k,v in r.items() if k!="voucher_lines"} for r in proposals],
            "status":rows[0]["status"] if len(rows)==1 else "存在歧义" if rows else "无候选"})
    return result


def validate_register_subjects(rows, accounts):
    from .historical_trial import same_subject_name
    for row in rows:
        names = {}
        for ref in row["references"]:
            for line in ref.get("attributed_lines", ref.get("counterpart_lines", [])):
                code = str(line.get("subject_code") or "")
                if code:
                    names.setdefault(code, set()).add(str(line.get("subject_name") or ""))
        checked = []
        for code in row["subjects"]:
            account = accounts.get(code)
            source_names = names.get(code, set())
            status = ("科目缺失" if not account else "科目已停用" if not account.is_active else
                      "名称待核实" if not source_names or not all(
                          same_subject_name(name, account.name, code) for name in source_names)
                      else "编码名称一致")
            checked.append({"code":code,"name":account.name if account else None,
                            "account_id":account.id if account else None,
                            "category":account.category if account else None,
                            "normal_side":account.normal_side if account else None,
                            "requires_party":account.requires_party if account else None,
                            "requires_project":account.requires_project if account else None,
                            "source_names":sorted(source_names),"status":status})
        row["account_checks"] = checked
    return rows


@router.get("/document-subject-register")
def historical_document_subject_register(entity_id: int, offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200), _: CurrentUser = Depends(require_roles(*READ)),
        db: Session = Depends(get_db)):
    from collections import Counter
    vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
        HistoricalVoucher.period_ym <= "9999-12")).all()
    invoices = db.scalars(select(Invoice).where(Invoice.entity_id == entity_id,
        Invoice.issue_date <= date(9999,12,31)).order_by(Invoice.issue_date.desc(), Invoice.id)).all()
    bank_rows = load_bank_movement_review(db, entity_id, through="9999-12")
    transactions = db.scalars(select(BankTransaction).where(BankTransaction.entity_id == entity_id,
        BankTransaction.period_ym <= "9999-12")).all()
    rows = document_subject_register(vouchers, invoices, bank_rows, transactions)
    accounts = {a.code:a for a in db.scalars(select(Account))}
    validate_register_subjects(rows, accounts)
    from .historical_invoice_categories import HistoricalInvoiceCategory
    from app.modules.business_bridge.models import alloc
    from app.modules.foundation.models import BusinessLine
    categories = dict(db.execute(select(HistoricalInvoiceCategory.invoice_id,
        HistoricalInvoiceCategory.category).join(Invoice, Invoice.id == HistoricalInvoiceCategory.invoice_id)
        .where(Invoice.entity_id == entity_id)).all())
    business_names = defaultdict(set)
    for iid, name in db.execute(select(alloc.c.invoice_id, BusinessLine.name)
            .join(Invoice, Invoice.id == alloc.c.invoice_id)
            .join(BusinessLine, BusinessLine.id == alloc.c.business_line_id)
            .where(Invoice.entity_id == entity_id, alloc.c.active.is_(True))):
        business_names[iid].add(name)
    invoice_by_id = {i.id:i for i in invoices}
    bank_by_id = {t.id:t for t in transactions}
    for row in rows:
        if row["kind"] == "invoice":
            inv = invoice_by_id[row["id"]]
            row.update(category=categories.get(inv.id), tax_status=inv.tax_status,
                       tax_amount=str(inv.tax_amount), businesses=sorted(business_names[inv.id]),
                       project_id=inv.project_id)
        else:
            tx = bank_by_id[row["id"]]
            row.update(category=tx.accounting_mode, tax_status=None, tax_amount=None,
                       businesses=[], project_id=tx.project_id, bank_account_id=tx.bank_account_id)
    return {"total":len(rows),"summary":dict(Counter(r["status"] for r in rows)),
        "rows":rows[offset:offset+limit],"posting_allowed":False}

@router.get("/document-subject-register/export")
def export_document_subject_register(entity_id: int,
        actor: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    from fastapi.encoders import jsonable_encoder
    from fastapi.responses import JSONResponse
    data = historical_document_subject_register(entity_id, offset=0, limit=10**9, _=actor, db=db)
    return JSONResponse(content=jsonable_encoder({"entity_id":entity_id,"scope":"全部已导入期间",
        **data}), headers={"Content-Disposition":'attachment; filename="document-subject-register.json"',
                           "Cache-Control":"no-store"})


def link_cloud_invoice_vouchers(headers, vouchers):
    """Cloud voucher IDs establish voucher context, never individual line allocation."""
    by_id = defaultdict(list)
    from collections import Counter
    usage = Counter((str(h.get('pid') or h.get('pId') or ''), str(h.get('vid') or '')) for h in headers)
    for voucher in vouchers:
        header = voucher.source_header or {}
        cloud_id = str(header.get("凭证ID") or "")
        period_id = str(header.get("期间ID") or "")
        if cloud_id and period_id:
            by_id[(period_id, cloud_id)].append(voucher)
    result = []
    for header in headers:
        number = str(header.get("发票号码") or "")
        key = (str(header.get("pid") or header.get("pId") or ""),
               str(header.get("vid") or ""))
        matches = by_id.get(key, [])
        attribution = {"status":"待核实单票分录", "attributed_lines":[]}
        if len(matches) == 1 and re.fullmatch(r"[0-9]{8,32}", number) and header.get("价税合计") is not None:
            from .historical_invoice_categories import invoice_voucher_subjects
            from decimal import InvalidOperation
            try:
                gross = Decimal(str(header['价税合计']).replace(',', '').strip()).copy_abs()
                if not gross.is_finite():
                    raise ValueError('金额无效')
                proposal = invoice_voucher_subjects(matches[0].lines, number, gross)
                # Only a balanced, amount-matched single-invoice voucher supplies all lines.
                if proposal["status"] == "单票金额与凭证一致待审核":
                    attribution = proposal
                else:
                    attribution = {"status":proposal["status"], "attributed_lines":[]}
                if not attribution['attributed_lines'] and usage[key] == 1:
                    lines = matches[0].lines
                    debit = sum((Decimal(str(l.get('debit') or 0)) for l in lines), Decimal(0))
                    credit = sum((Decimal(str(l.get('credit') or 0)) for l in lines), Decimal(0))
                    other_numbers = {n for line in lines for n in invoice_numbers_in_memo(line.get('memo'))} - {number}
                    if gross > 0 and abs(debit) == gross and abs(credit) == gross and not other_numbers:
                        attribution = {'status':'云端单票关联且金额平衡，待审核', 'attributed_lines':lines}
            except (InvalidOperation, ValueError, TypeError):
                pass
        result.append({"number":number,"cloud_voucher_id":key[1], "attribution":attribution,
            "status":"凭证ID对应，分录归属待核实" if len(matches)==1 else
                     "凭证ID不唯一" if matches else "未匹配凭证ID",
            "vouchers":[{"id":v.id,"voucher_no":v.voucher_no,"period":v.period_ym,
                         "lines":v.lines} for v in matches]})
    # Amount and direction can suggest a unique operating line within the cloud-linked
    # voucher. Keep these separate from attributed lines until reviewed.
    candidate_sets = []
    usage = Counter()
    for header, row in zip(headers, result):
        candidates = []
        if row['attribution']['attributed_lines'] and len(row['vouchers']) == 1:
            voucher = row['vouchers'][0]
            for index, line in enumerate(voucher['lines']):
                if line in row['attribution']['attributed_lines']:
                    usage[(voucher['id'], index)] += 1
        direction = header.get('direction') or header.get('_direction')
        if not row['attribution']['attributed_lines'] and len(row['vouchers']) == 1 and direction in ('input','output'):
            try:
                amounts = {abs(Decimal(str(header.get(k) or 0).replace(',', '').strip()))
                           for k in ('合计金额', '价税合计')}
                amounts = {amount for amount in amounts if amount.is_finite() and amount > 0}
                voucher = row['vouchers'][0]
                if amounts:
                    for index, line in enumerate(voucher['lines']):
                        code = str(line.get('subject_code') or '')
                        if not code or code.startswith(('1001','1002','1012','1122','2202','2203','2221','2241')):
                            continue
                        amount = Decimal(str(line.get('debit' if direction == 'input' else 'credit') or 0))
                        gross = Decimal(str(header.get('价税合计') or 0).replace(',', '').strip())
                        if not amount.is_finite() or not gross.is_finite() or amount * gross <= 0:
                            continue
                        if abs(amount) in amounts:
                            candidates.append((voucher['id'], index, line))
            except (ArithmeticError, ValueError, TypeError):
                candidates = []
        candidate_sets.append(candidates)
        for vid, index, _ in candidates:
            usage[(vid,index)] += 1
    for row, candidates in zip(result, candidate_sets):
        row['subject_candidates'] = []
        if len(candidates) == 1:
            vid, index, line = candidates[0]
            if usage[(vid,index)] == 1:
                row['subject_candidates'] = [line]
    # Some historical invoices have no cloud voucher ID. Exact invoice numbers
    # in imported voucher memos provide separate, review-only evidence.
    number_counts = Counter(r['number'] for r in result)
    wanted = {r['number'] for r in result if not r['vouchers'] and number_counts[r['number']] == 1
              and re.fullmatch(r'[0-9]{8,32}', r['number'])}
    memo_index = defaultdict(list)
    if wanted:
        for voucher in vouchers:
            found = {n for line in voucher.lines for n in invoice_numbers_in_memo(line.get('memo')) if n in wanted}
            for number in found:
                memo_index[number].append(voucher)
    from .historical_invoice_categories import invoice_voucher_subjects
    for header, row in zip(headers, result):
        row['memo_vouchers'] = []
        matches = memo_index.get(row['number'], [])
        if len(matches) != 1:
            continue
        voucher = matches[0]
        try:
            gross = Decimal(str(header.get('价税合计')).replace(',', '').strip())
            if not gross.is_finite():
                continue
            proposal = invoice_voucher_subjects(voucher.lines, row['number'], gross)
        except (ArithmeticError, ValueError, TypeError):
            continue
        if proposal['attributed_lines']:
            row['subject_candidates'] = proposal['attributed_lines']
            row['memo_vouchers'] = [{'number':voucher.voucher_no,'period':voucher.period_ym,
                                     'status':proposal['status']}]
            for index, line in enumerate(voucher.lines):
                if line in proposal['attributed_lines']:
                    usage[(voucher.id,index)] += 1
    # Additional candidates require an exact party in the memo, the same
    # period, direction and amount. Shared lines remain unassigned.
    amount_index = defaultdict(list)
    for voucher in vouchers:
        for index, line in enumerate(voucher.lines):
            code = str(line.get('subject_code') or '')
            if not code or code.startswith(('1001','1002','1012','1122','2202','2203','2221','2241')):
                continue
            for direction, side in (('input','debit'),('output','credit')):
                amount = abs(Decimal(str(line.get(side) or 0)))
                if amount:
                    amount_index[(voucher.period_ym,direction,amount)].append((voucher,index,line))
    fallback, fallback_usage = [], Counter()
    for header, row in zip(headers, result):
        found = {}
        direction = header.get('direction') or header.get('_direction')
        party = str(header.get('供应商名称' if direction == 'input' else '客户名称') or '').strip()
        period = str(header.get('开票日期') or '')[:7]
        if not row['subject_candidates'] and not row['attribution']['attributed_lines'] and len(party) >= 4:
            try:
                amounts = {abs(Decimal(str(header.get(k) or 0).replace(',', ''))) for k in ('合计金额','价税合计')}
                for amount in amounts - {Decimal(0)}:
                    if not amount.is_finite():
                        continue
                    for voucher, index, line in amount_index.get((period,direction,amount), []):
                        memo = str(line.get('memo') or '')
                        refs = invoice_numbers_in_memo(memo)
                        if party in memo and not (refs - {row['number']}) and not usage[(voucher.id,index)]:
                            found[(voucher.id,index)] = (voucher,line)
            except (ArithmeticError, ValueError, TypeError):
                found = {}
        fallback.append(found)
        fallback_usage.update(found.keys())
    for row, found in zip(result, fallback):
        if len(found) == 1:
            key, (voucher, line) = next(iter(found.items()))
            if fallback_usage[key] == 1:
                row['subject_candidates'] = [line]
                row['memo_vouchers'] = [{'number':voucher.voucher_no,'period':voucher.period_ym,
                                        'status':'期间、方向、金额及对方名称匹配，待审核'}]
    from .historical_group_matching import grouped_invoice_matches
    for index, evidence in grouped_invoice_matches(headers, vouchers).items():
        if not result[index]['attribution']['attributed_lines'] and (
                not result[index]['subject_candidates'] or evidence['status'] in
                ('凭证摘要票号及金额一致','关联凭证摘要含票号，批次合计一致')):
            result[index]['group_match'] = evidence
            if evidence['status'] in ('凭证摘要票号及金额一致','关联凭证摘要含票号，批次合计一致'):
                result[index]['subject_candidates'] = []
    return result


def invoice_history_hints(db, entity_id, invoices):
    """Batch lookup explicit historical references for the visible invoice page."""
    numbers = {i.invoice_no for i in invoices if re.fullmatch(r'[0-9]{8,32}', i.invoice_no)}
    if not numbers:
        return {}
    pattern = r'(^|[^0-9])(' + '|'.join(sorted(numbers)) + r')([^0-9]|$)'
    vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
        HistoricalVoucher.lines.cast(String).op('~')(pattern))).all()
    from .historical_invoice_categories import invoice_voucher_subjects
    result = defaultdict(list)
    for inv in invoices:
        if inv.invoice_no not in numbers:
            continue
        for voucher in vouchers:
            proposal = invoice_voucher_subjects(voucher.lines, inv.invoice_no, inv.total_amount)
            if proposal['attributed_lines']:
                result[inv.id].append({'voucher_no':voucher.voucher_no,'period':voucher.period_ym,
                    'status':proposal['status'], 'subjects':{str(l['subject_code']):str(l.get('subject_name') or '')
                        for l in proposal['attributed_lines'] if l.get('subject_code')}})
    return dict(result)


@router.get('/subject-snapshot')
def subject_snapshot(entity_id: int, _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    from app.modules.foundation.models import Entity
    from .historical_subject_snapshot import read_subject_snapshot
    from app.core.errors import AppError
    entity = db.get(Entity, entity_id)
    if not entity:
        raise AppError('ENTITY_NOT_FOUND', '主体不存在', status_code=404)
    try:
        data = read_subject_snapshot(entity_id, entity.name, db=db)
    except (ValueError, OSError):
        raise AppError('SUBJECT_SNAPSHOT_INVALID', '本地历史科目台账校验失败', status_code=409)
    if not data:
        raise AppError('SUBJECT_SNAPSHOT_MISSING', '本机尚未生成该主体的历史科目台账', status_code=404)
    from app.modules.treasury.models import BankTransaction
    current = {t.id:t for t in db.scalars(select(BankTransaction).where(BankTransaction.entity_id == entity_id))}
    bank_rows = {}
    for row in data['bank_transactions']:
        tx = current.get(row['id'])
        if tx and str(tx.tx_date) == row['date'] and tx.direction == row['direction'] and tx.amount == Decimal(row['amount']):
            bank_rows[str(tx.id)] = row['references']
    return {'generated_at':data['generated_at'],'source_sha256':data['source_sha256'],
            'bank_rows':bank_rows,
            'posting_allowed':False}


@router.get("/cloud-invoice-voucher-links")
def cloud_invoice_voucher_links(entity_id: int, period: str = Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
        _: CurrentUser = Depends(require_roles(*READ)), db: Session = Depends(get_db)):
    from app.modules.tax_integration.router import entity_check
    from app.modules.tax_integration.lemon_read import read_finance, read_period_invoices
    from app.core.errors import AppError
    from collections import Counter
    entity = entity_check(db, entity_id)
    periods = read_finance(entity)
    match = next((p for p in periods if f"{p['year']}-{int(p['month']):02d}" == period), None)
    if not match:
        raise AppError("PERIOD_NOT_FOUND", "云端期间不存在", status_code=404)
    headers_all = []
    invoice_lines = defaultdict(list)
    for direction in ("input", "output"):
        headers, entries, truncated = read_period_invoices(entity, direction, match["id"])
        if truncated:
            raise AppError("LEMON_INVOICE_TOO_LARGE", "云端数据未完整读取", status_code=409)
        # The period query itself scopes the returned headers.
        headers_all.extend({**h, "direction":direction, "_direction":direction} for h in headers)
        for entry in entries:
            number = str(entry.get('发票号码') or '')
            invoice_lines[(direction, number)].append({'name':entry.get('ename'),
                'tax_rate':entry.get('taxRateText'), 'amount':entry.get('金额'), 'tax':entry.get('税额'),
                'tax_category':entry.get('taxProjectText'), 'category':entry.get('invoiceCategory')})
    for header in headers_all:
        header['_line_names'] = [l['name'] for l in invoice_lines[
            (header['direction'], str(header.get('发票号码') or ''))]]
    # Memo references can point to a voucher in a different accounting period.
    vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id)).all()
    rows = link_cloud_invoice_vouchers(headers_all, vouchers)
    for row, header in zip(rows, headers_all):
        row['direction'] = header['direction']
        row['invoice_lines'] = invoice_lines[(header['direction'], row['number'])]
    return {"period":period,"rows":rows,"summary":dict(Counter(r["status"] for r in rows)),
            "group_matches":sum(bool(r.get('group_match')) for r in rows),
            "posting_allowed":False}
