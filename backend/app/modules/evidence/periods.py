"""Original evidence accounting-period policy. Dates are business dates, not upload timestamps."""
from __future__ import annotations

import calendar
import re
from datetime import date
from io import BytesIO
from app.core.errors import AppError
from app.modules.evidence.original_view import date_text, pick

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
    if not kind:
        bounds(code)
        return {"period_code": code, "period_source": "declared_only"}
    if code is not None:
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
            if kind == "sales_ledger" and not filename.lower().endswith(".xlsx"):
                raise ValueError("销售单明细账只接受约定的 XLSX 格式")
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
    if code is None:
        code = inferred_code(start, end)
        if code == "MIXED":
            raise AppError("PERIOD_OUT_OF_RANGE", f"实际日期 {start} 至 {end} 跨越多个管理期间，请按历史初始化或自然月分别导出原件", status_code=422)
    first, last = bounds(code)
    if (first and start < first) or end > last:
        raise AppError("PERIOD_OUT_OF_RANGE", f"实际日期 {start} 至 {end} 超出所选期间 {code}，请重新导出该期间原件", status_code=422)
    dates.pop("missing")
    return {**dates, "period_code": code, "period_source": "validated_upload"}
