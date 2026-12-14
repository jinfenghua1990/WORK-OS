from __future__ import annotations

from decimal import Decimal, InvalidOperation
from io import BytesIO

from openpyxl import load_workbook

from app.core.errors import AppError

SALES_HEADERS = (
    "下单时间", "订单编号", "网店订单号", "销售渠道", "物流公司", "物流单号", "发货仓库",
    "客户编号", "客户名称", "客户账号", "收货人", "地址", "货品编号", "货品名称", "规格",
    "货品条码", "数量", "单价", "优惠", "折扣", "金额", "货品成本", "分摊后单价", "分摊金额",
    "分摊后金额", "费用分摊", "毛利", "毛利率", "未税毛利", "未税毛利率(%)", "货品级发货时间",
)
SALES_SHEET = "销售单明细账"


def allocated_amount(value, *, row_number=None):
    label = f"第 {row_number} 行：" if row_number is not None else ""
    try:
        number = Decimal(str(value).strip())
        if not number.is_finite():
            raise InvalidOperation()
    except (InvalidOperation, ValueError):
        raise AppError(
            "INVALID_SALES_ALLOCATED_AMOUNT",
            f"{label}分摊后金额为空或无效，请重新导出原表；不使用其他金额代替",
            status_code=422,
        ) from None
    return number


def read_sales_workbook(data: bytes, filename: str) -> list[dict[str, str]]:
    """Accept precisely the company sales-detail export, preserving source column order."""
    advice = "请上传原版《销售单明细账》XLSX，不接受其他格式、改名的工作表或更改过的表头"
    if not filename.lower().endswith(".xlsx"):
        raise AppError("INVALID_SALES_TEMPLATE", advice, status_code=422)
    try:
        wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
        try:
            if wb.sheetnames != [SALES_SHEET]:
                raise AppError("INVALID_SALES_TEMPLATE", advice, status_code=422)
            sheet = wb[SALES_SHEET]
            sheet.reset_dimensions()
            rows = sheet.iter_rows(values_only=True)
            header = tuple(next(rows, ()))
            if header != SALES_HEADERS:
                raise AppError("INVALID_SALES_TEMPLATE", advice, status_code=422)
            records = []
            for row_number, row in enumerate(rows, start=2):
                if not any(cell not in (None, "") for cell in row):
                    continue
                if any(cell not in (None, "") for cell in row[len(SALES_HEADERS):]):
                    raise AppError("INVALID_SALES_TEMPLATE", advice, status_code=422)
                record = {
                    key: str(row[idx]).strip() if idx < len(row) and row[idx] is not None else ""
                    for idx, key in enumerate(SALES_HEADERS)
                }
                if any(not record[key] for key in ("下单时间", "订单编号", "销售渠道", "货品编号", "数量")):
                    raise AppError("INCOMPLETE_SALES_ROW", f"第 {row_number} 行缺少订单明细必填字段", status_code=422)
                allocated_amount(record["分摊后金额"], row_number=row_number)
                records.append(record)
            if not records:
                raise AppError("EMPTY_IMPORT_ROWS", "销售单明细账没有有效数据行", status_code=422)
            return records
        finally:
            wb.close()
    except AppError:
        raise
    except Exception as exc:
        raise AppError("INVALID_SALES_TEMPLATE", advice, status_code=422) from exc
