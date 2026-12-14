"""Read archived tables into positional raw rows only; never infer a business event."""

from io import BytesIO
from openpyxl import load_workbook
from app.core.errors import AppError
from app.modules.evidence.original_view import cell_text
from app.modules.evidence.sales_template import read_sales_workbook


def parse_original(data: bytes, filename: str, category: str) -> list[dict]:
    if category.removeprefix("import_") == "sales_ledger":
        return read_sales_workbook(data, filename)
    if not filename.lower().endswith(".xlsx"):
        from app.modules.evidence.service import _parse_tabular_rows
        return _parse_tabular_rows(data, filename)
    workbook = load_workbook(BytesIO(data), read_only=True, data_only=False)
    result = []
    try:
        for sheet in workbook.worksheets:
            # Bank exports sometimes claim A1:A1 despite having hundreds of rows.
            # Iterate actual populated rows, not the advertised worksheet size.
            sheet.reset_dimensions()
            for row_number, values in enumerate(sheet.iter_rows(values_only=True), 1):
                if row_number > 100_000 or len(result) > 100_000:
                    raise AppError("ARCHIVE_PARSE_LIMIT", "\u539f\u59cb\u8868\u884c\u6570\u8d85\u8fc7\u89e3\u6790\u4e0a\u9650", status_code=422)
                if any(v is not None and cell_text(v).strip() for v in values):
                    result.append({"sheet": sheet.title, "row": row_number, "cells": [cell_text(v) for v in values]})
    finally:
        workbook.close()
    return result

