from decimal import Decimal
from io import BytesIO

import pytest
from openpyxl import Workbook

from app.core.errors import AppError
from app.modules.evidence.sales_template import SALES_HEADERS, SALES_SHEET, allocated_amount, read_sales_workbook


def workbook(values, *, headers=SALES_HEADERS, name=SALES_SHEET):
    book = Workbook()
    sheet = book.active
    sheet.title = name
    sheet.append(headers)
    for value in values:
        fields = {"下单时间": "2026-11-19", "订单编号": "JY202611190017", "销售渠道": "同店",
                  "货品编号": "SKU", "数量": 1, "分摊后金额": value, "金额": 99}
        sheet.append([fields.get(header) for header in headers])
    buffer = BytesIO()
    book.save(buffer)
    book.close()
    return buffer.getvalue()


@pytest.mark.parametrize(("values", "total"), [
    ([12.63, 14.04, 14.03], Decimal("40.70")),
    ([0, 0, 0, 41.70], Decimal("41.70")),
])
def test_sales_preserves_lines_zero_and_allocated_amount(values, total):
    rows = read_sales_workbook(workbook(values), "export.xlsx")
    assert len(rows) == len(values)
    assert sum(allocated_amount(row["分摊后金额"]) for row in rows) == total


@pytest.mark.parametrize("value", [None, " ", "NaN", "abc"])
def test_invalid_allocated_amount_never_defaults_to_original(value):
    with pytest.raises(AppError, match="分摊后金额"):
        read_sales_workbook(workbook([value]), "export.xlsx")


@pytest.mark.parametrize(("headers", "name", "filename"), [
    (SALES_HEADERS[:-1], SALES_SHEET, "export.xlsx"),
    (SALES_HEADERS, "汇总", "export.xlsx"),
    (SALES_HEADERS, SALES_SHEET, "export.csv"),
    (SALES_HEADERS, SALES_SHEET, "export.json"),
])
def test_only_original_sales_template(headers, name, filename):
    with pytest.raises(AppError):
        read_sales_workbook(workbook([0], headers=headers, name=name), filename)
