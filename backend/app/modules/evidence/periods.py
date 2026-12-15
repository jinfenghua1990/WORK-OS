"""Original evidence accounting-period policy. Dates are business dates, not upload timestamps."""
from __future__ import annotations

import calendar
import re
from datetime import date
from io import BytesIO
from app.core.errors import AppError
from app.modules.evidence.original_view import date_text, pick
from app.modules.evidence.sales_template import read_sales_workbook

CUTOFF = date(2026, 10, 31)
START = date(2026, 11, 1)
FIELDS = {
    "bank_statement": ("交易日期", "交易时间", "记账日期", "交易日", "tx_date", "biz_date", "日期", "date"),
    "invoice_input": ("开票日期", "issue_date"),
    "invoice_output": ("开票日期", "issue_date"),
    "sales_ledger": ("下单时间", "订单日期", "下单日期", "单据日期", "biz_date"),
}


def kind_for(category):
    kind = (category or "").removeprefix("import_").replace("invoice_register_", "invoice_")
    return kind if kind in FIELDS else None


def bounds(code):
    if code == "INIT":
        return None, CUTOFF
    if not isinstance(code, str) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", code):
        raise AppError("PERIOD_REQUIRED", "请选择历史初始化或有效的月度期间", status_code=422)
    year, month = map(int, code.split("-"))
    if not 2026 <= year <= 2100:
        raise AppError("PERIOD_REQUIRED", "月度期间必须从2026年11月开始", status_code=422)
    first = date(year, month, 1)
    if first < START:
        raise AppError("PERIOD_REQUIRED", "2026年10月及以前请选择历史初始化", status_code=422)
    return first, date(year, month, calendar.monthrange(year, month)[1])


def record_dates(rows, kind):
    first = last = None
    count = missing = 0
    for raw in rows:
        if not isinstance(raw, dict):
            count += 1
            missing += 1
            continue
        if kind.startswith("invoice_") and "sheet" in raw and "fields" in raw:
            if raw["sheet"] != "发票基础信息":
                continue
            row = raw["fields"]
        else:
            row = raw
        if not isinstance(row, dict):
            count += 1
            missing += 1
            continue
        if kind.startswith("invoice_") and pick(row, "序号") in {"合计行", "合计", "总计", "小计"}:
            continue
        count += 1
        value = date_text(pick(row, *FIELDS[kind]))
        if not value:
            missing += 1
            continue
        day = date.fromisoformat(value)
        first = day if first is None else min(first, day)
        last = day if last is None else max(last, day)
    return {"period_start": first, "period_end": last, "period_rows": count, "missing": missing}


def inferred_code(start, end):
    if not start or not end:
        return None
    if end <= CUTOFF:
        return "INIT"
    if start >= START and (start.year, start.month) == (end.year, end.month):
        return start.strftime("%Y-%m")
    return "MIXED"


def inspect_upload(data, filename, category, code=None):
    kind = kind_for(category)
    if not kind and category in ("purchase_inbound_finished", "purchase_inbound_consumable"):
        if code is not None:
            bounds(code)
        if not data:
            raise AppError("EMPTY_FILE", "不能导入空文件", status_code=422)
        try:
            from app.modules.coffee.receipt_service import _normalize_procurement_rows, _parse_erp_rows
            from app.modules.coffee.service import _parse_iso_date
            norm_rows = _normalize_procurement_rows(_parse_erp_rows(data, filename))
            valid_dates = [
                d for d in (
                    _parse_iso_date(r.get("入库日期") or r.get("入库时间") or r.get("创建时间"))
                    for r in norm_rows
                ) if d is not None
            ]
        except AppError:
            valid_dates = []
        except Exception:
            valid_dates = []
        if valid_dates:
            start, end = min(valid_dates), max(valid_dates)
            resolved = code or inferred_code(start, end)
            return {
                "period_start": start,
                "period_end": end,
                "period_rows": len(norm_rows),
                "period_code": resolved,
                "period_source": "validated_upload",
            }
        if code is not None:
            return {"period_code": code, "period_source": "declared_only"}
        raise AppError("PERIOD_PARSE_FAILED", "无法解析采购入库单日期，请核对文件格式或手动选择期间", status_code=422)
    if not kind:
        bounds(code)
        return {"period_code": code, "period_source": "declared_only"}
    # Sales ledger originals are classified by their own dates; ignore stale
    # period selections from the upload screen so November is never tagged INIT.
    infer_sales_period = kind == "sales_ledger"
    if code is not None and not infer_sales_period:
        bounds(code)
    if not data:
        raise AppError("EMPTY_FILE", "不能导入空文件", status_code=422)
    try:
        if kind.startswith("invoice_"):
            if not filename.lower().endswith(".xlsx"):
                raise ValueError("发票须使用税务双表 XLSX")
            from openpyxl import load_workbook
            from app.modules.treasury.invoice_workbook import rows as invoice_rows, json_row
            wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
            try:
                if not {"发票基础信息", "信息汇总表"}.issubset(wb.sheetnames):
                    raise ValueError("缺少税务双表")
                rows = [json_row(r) for _, r in invoice_rows(wb["发票基础信息"])]
            finally:
                wb.close()
        else:
            from app.modules.evidence.service import _parse_tabular_rows
            if kind == "sales_ledger":
                rows = read_sales_workbook(data, filename)
            else:
                if not filename.lower().endswith((".csv", ".xlsx", ".json")):
                    raise ValueError("必须使用支持的表格原件")
                rows = _parse_tabular_rows(data, filename)
        dates = record_dates(rows, kind)
    except AppError:
        raise
    except Exception as exc:
        raise AppError("PERIOD_PARSE_FAILED", "无法解析该凭证的原始日期，请核对文件格式", status_code=422) from exc
    start, end = dates["period_start"], dates["period_end"]
    if not start or not end or dates["missing"]:
        raise AppError("PERIOD_DATE_MISSING", f"没有有效业务日期或有 {dates['missing']} 行日期无法识别，禁止归入已核验期间", status_code=422)
    if infer_sales_period or code is None:
        code = inferred_code(start, end)
    # R2 originals must remain archivable even when a source file spans periods.
    # MIXED is a review label; it does not represent a business posting period.
    if code == "MIXED":
        dates.pop("missing")
        return {**dates, "period_code": code, "period_source": "validated_upload"}
    first, last = bounds(code)
    if (first and start < first) or end > last:
        raise AppError("PERIOD_OUT_OF_RANGE", f"实际日期 {start} 至 {end} 超出所选期间 {code}，请重新导出该期间原件", status_code=422)
    dates.pop("missing")
    return {**dates, "period_code": code, "period_source": "validated_upload"}


def detect_category(data, filename, entities):
    """Identify supported original formats from content, never from filename alone."""
    if not data:
        raise AppError("EMPTY_FILE", "文件为空", status_code=422)
    try:
        if filename.lower().endswith(".xlsx"):
            from openpyxl import load_workbook
            from app.modules.treasury.invoice_workbook import rows as invoice_rows, json_row
            wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
            try:
                if {"发票基础信息", "信息汇总表"}.issubset(wb.sheetnames):
                    base = [json_row(r) for _, r in invoice_rows(wb["发票基础信息"])]
                    base = [r for r in base if pick(r, "序号") not in {"合计行", "合计", "总计", "小计"}]
                    matches = []
                    for entity in entities:
                        for direction, names, tax_fields in (
                            ("input", ("购买方名称", "购方名称", "买方名称"), ("购方识别号", "购买方识别号", "购方纳税人识别号")),
                            ("output", ("销方名称", "销售方名称"), ("销方识别号", "销售方识别号", "销方纳税人识别号")),
                        ):
                            if base and all(
                                pick(r, *names) == entity.name.strip()
                                and (not entity.tax_id or not pick(r, *tax_fields) or
                                     pick(r, *tax_fields).upper() == entity.tax_id.strip().upper())
                                for r in base
                            ):
                                matches.append(("invoice_" + direction, entity.id))
                    if len(matches) != 1:
                        raise AppError("INVOICE_DIRECTION_UNVERIFIED",
                                       "无法唯一识别发票所属公司及进销项方向，请核对税务原表与经营主体", status_code=422)
                    return matches[0]
            finally:
                wb.close()
        if not filename.lower().endswith((".csv", ".xlsx", ".json")):
            raise AppError("UNSUPPORTED_ORIGINAL", "此入口仅自动识别银行流水、税务双表发票、约定的销售单明细账；其他附件请使用分类归档", status_code=422)
        from app.modules.evidence.service import _parse_tabular_rows
        rows = _parse_tabular_rows(data, filename)
        headers = set(rows[0]) if rows else set()
        sales = bool(headers.intersection(("订单号", "网店订单号", "订单编号", "单据编号"))) and bool(
            headers.intersection(FIELDS["sales_ledger"])) and "分摊后金额" in headers and bool(
            headers.intersection(("销售渠道", "店铺", "店铺名称"))) and bool(
            headers.intersection(("货品编号", "货品编码", "SKU", "商家编码", "sku_code")))
        bank = bool(headers.intersection(("交易日期", "交易时间", "记账日期", "交易日", "tx_date"))) and bool(
            headers.intersection(("流水号", "银行流水号", "交易流水号", "交易序号", "交易参考号", "收支方向", "借贷方向",
                                  "收入金额", "支出金额", "汇入金额", "汇出金额", "借方发生额", "贷方发生额", "贷方金额", "借方金额"))) and bool(
            headers.intersection(("金额", "交易金额", "amount", "收入金额", "支出金额", "汇入金额", "汇出金额", "贷方发生额", "借方发生额", "借方金额", "贷方金额")))
        if sales and not bank:
            if not filename.lower().endswith(".xlsx"):
                raise AppError("UNSUPPORTED_SALES_FORMAT", "销售单明细账仅接受约定的 XLSX 文件", status_code=422)
            read_sales_workbook(data, filename)
            return "sales_ledger", None
        if bank and not sales:
            return "bank_statement", None
    except AppError:
        raise
    except Exception as exc:
        raise AppError("ORIGINAL_DETECTION_FAILED", "无法读取原件格式，请检查文件", status_code=422) from exc
    raise AppError("ORIGINAL_TYPE_UNKNOWN", "无法可靠识别原件类型，请使用规定的银行流水、发票双表或销售单明细账格式", status_code=422)
