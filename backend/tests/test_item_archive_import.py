from io import BytesIO

from openpyxl import Workbook
from app.modules.coffee.item_import import parse_items


def test_item_import_preserves_barcode_and_uses_it_as_fallback_sku():
    result = parse_items("条形码,货品名称\n001234,咖啡\n".encode("utf-8"), "items.csv")
    assert result == [{"row": 2, "barcode": "001234", "name": "咖啡", "sku": "001234"}]


def test_item_import_reads_excel_number_format_and_explicit_sku():
    wb = Workbook()
    ws = wb.active
    ws.append(["条形码", "货品名称", "货品编码"])
    ws.append([123, "咖啡", "ABC"])
    ws["A2"].number_format = "000000"
    buf = BytesIO()
    wb.save(buf)
    wb.close()
    assert parse_items(buf.getvalue(), "items.xlsx") == [
        {"row": 2, "barcode": "000123", "name": "咖啡", "sku": "ABC"}]


def test_consumable_without_barcode_uses_explicit_code():
    assert parse_items("耗材编码,耗材名称\nBOX001,包装盒\n".encode(), "items.csv", allow_missing_barcode=True) == [
        {"row": 2, "barcode": "", "name": "包装盒", "sku": "BOX001"}]
