"""Read-only display helpers. Never write to the evidence or accounting tables."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from openpyxl import load_workbook


def cell_text(value: Any) -> str:
    return "" if value is None else str(value)


def original_grid(data: bytes, filename: str, sheet_index: int = 0, offset: int = 0, limit: int = 100) -> dict:
    """Positional cells (including blank/duplicate headers), not JSON objects keyed by header."""
    lower = filename.lower()
    if lower.endswith(".xlsx"):
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=False)
        try:
            names = workbook.sheetnames
            if not 0 <= sheet_index < len(names):
                raise ValueError("工作表不存在")
            sheet = workbook[names[sheet_index]]
            sheet.reset_dimensions()
            rows = []
            total = width = 0
            for idx, raw in enumerate(sheet.iter_rows(values_only=True)):
                total = idx + 1
                width = max(width, len(raw))
                if offset <= idx < offset + limit:
                    rows.append([cell_text(v) for v in raw])
            if width:
                rows = [row + [""] * (width - len(row)) if len(row) < width else row for row in rows]
            return {"sheets": names, "sheet_index": sheet_index, "total_rows": total, "column_count": width, "offset": offset, "rows": rows}
        finally:
            workbook.close()
    if sheet_index != 0:
        raise ValueError("工作表不存在")
    if lower.endswith(".csv"):
        try:
            decoded = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            decoded = data.decode("gb18030")
        records = list(csv.reader(io.StringIO(decoded, newline="")))
    elif lower.endswith(".json"):
        records = [[line] for line in data.decode("utf-8-sig").splitlines()]
    else:
        raise ValueError("此文件格式请下载原件查看")
    return {"sheets": [filename], "sheet_index": 0, "total_rows": len(records),
            "column_count": max(map(len, records), default=0), "offset": offset,
            "rows": records[offset:offset + limit]}


def pick(row: dict, *keys: str) -> str:
    return next((cell_text(row[k]).strip() for k in keys if k in row and cell_text(row[k]).strip()), "")


def money(value: str) -> Decimal | None:
    try:
        number = Decimal(value.replace(",", ""))
        return number if number.is_finite() else None
    except InvalidOperation:
        return None


def date_text(value: str) -> str | None:
    try:
        return date.fromisoformat(value[:10].replace("/", "-")).isoformat()
    except ValueError:
        try:
            return datetime.strptime(value[:8], "%Y%m%d").date().isoformat()
        except ValueError:
            return None


def summarize_raw(rows: list[dict], batch_type: str) -> dict:
    # Invoice workbook header records only; detail rows would double-count monetary amounts.
    if batch_type.startswith("invoice_register_"):
        rows = [r["fields"] for r in rows if r.get("sheet") == "发票基础信息" and isinstance(r.get("fields"), dict)]
    dates = []
    totals: dict[str, dict[str, Decimal | None]] = {}
    for row in rows:
        dt = date_text(pick(row, "交易日期", "交易时间", "开票日期", "业务日期", "日期", "tx_date", "biz_date", "date"))
        if dt:
            dates.append(dt)
        currency = pick(row, "币种", "货币", "currency") or "币种未标明"
        currency = {"人民币": "CNY", "人民币元": "CNY"}.get(currency, currency)
        if batch_type == "bank_statement":
            income = money(pick(row, "收入金额", "汇入金额", "贷方发生额", "收入", "贷方金额"))
            expense = money(pick(row, "支出金额", "汇出金额", "借方发生额", "支出", "借方金额"))
            if income is not None and expense is None and any(k in row and not cell_text(row[k]).strip() for k in ("支出金额", "汇出金额", "借方发生额", "支出", "借方金额")):
                expense = Decimal(0)
            if expense is not None and income is None and any(k in row and not cell_text(row[k]).strip() for k in ("收入金额", "汇入金额", "贷方发生额", "收入", "贷方金额")):
                income = Decimal(0)
            if income is None and expense is None:
                amount = money(pick(row, "金额", "交易金额", "amount"))
                direction = pick(row, "收支方向", "方向", "借贷方向", "direction").lower()
                if amount is not None:
                    if direction in {"收入", "收", "贷", "贷方", "转入", "in", "credit"}:
                        income, expense = abs(amount), Decimal(0)
                    elif direction in {"支出", "支", "借", "借方", "转出", "out", "debit"}:
                        income, expense = Decimal(0), abs(amount)
            fields = {"收入": income, "支出": expense}
        elif "invoice" in batch_type:
            net = pick(row, "未税金额", "不含税金额", "amount_excl_tax")
            if not net and "价税合计" in row and "税额" in row:
                net = pick(row, "金额")
            fields = {"未税": money(net),
                      "税额": money(pick(row, "税额", "tax_amount")),
                      "价税合计": money(pick(row, "价税合计", "含税金额", "gross"))}
        else:
            fields = {}
        group = totals.setdefault(currency, {})
        for name, value in fields.items():
            if name not in group:
                group[name] = value
            elif group[name] is None or value is None:
                group[name] = None
            else:
                group[name] += value
    return {"record_count": len(rows), "date_start": min(dates) if rows and len(dates) == len(rows) else None,
            "date_end": max(dates) if rows and len(dates) == len(rows) else None,
            "amounts": {currency: {k: str(v) if v is not None else None for k, v in group.items()}
                        for currency, group in totals.items() if group}}


def bank_source_grid(data: bytes, filename: str) -> tuple[list[str], list[tuple[list[str], dict]]]:
    """Mirror the existing import's row selection while returning original positional cells."""
    if filename.lower().endswith(".xlsx"):
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        try:
            ws = wb.active
            ws.reset_dimensions()
            rows = [[cell_text(v) for v in row] for row in ws.iter_rows(values_only=True)]
        finally:
            wb.close()
        rows = [row for row in rows if any(v.strip() for v in row)]
        if not rows:
            return [], []
        header = rows[0]
        mapped_headers = [v.strip() or f"col_{i+1}" for i, v in enumerate(header)]
        result = []
        for row in rows[1:]:
            mapped = {name: row[i].strip() if i < len(row) else "" for i, name in enumerate(mapped_headers)}
            if any(mapped.values()):
                result.append((row, mapped))
        return header, result
    if filename.lower().endswith(".csv"):
        try:
            decoded = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            decoded = data.decode("gb18030")
        records = list(csv.reader(io.StringIO(decoded, newline="")))
        if not records:
            return [], []
        header = records[0]
        result = []
        for row in records[1:]:
            mapped = {name.strip(): row[i].strip() if i < len(row) else "" for i, name in enumerate(header)}
            if any(mapped.values()):
                result.append((row, mapped))
        return header, result
    return [], []
