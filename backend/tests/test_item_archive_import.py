from io import BytesIO

from openpyxl import Workbook
from app.modules.coffee.item_import import parse_items


def test_shared_barcode_with_separate_consumable_code(monkeypatch):
    from unittest.mock import Mock
    from app.modules.coffee import item_import as imp
    db = Mock()
    monkeypatch.setattr(imp.service, "_get_entity_and_minor", lambda *_: None)
    monkeypatch.setattr(imp.service, "_get_uom_map", lambda *_: {"pcs": 0})
    goods = imp.Item(sku_code="001", barcode="001", item_type="finished", is_active=True)
    existing = [goods]
    # 新代码会额外查询单位表（uoms），mock 按语句区分返回
    db.scalars.side_effect = lambda stmt: [] if "FROM uoms" in str(stmt) else existing
    data = "编码,名称,条码\nHC-001,包装盒,001\n".encode()
    args = (db, None, data, "items.csv", 1, "consumable", "pcs", False)
    row = imp.import_archive(*args)["rows"][0]
    assert (row["sku"], row["status"]) == ("HC-001", "new")
    existing.append(imp.Item(sku_code="HC-001", barcode="001", name="包装盒",
                             item_type="consumable", is_active=True, uom_code="pcs"))
    assert imp.import_archive(*args)["counts"]["duplicate"] == 1


def test_delete_item_blocks_references_and_preserves_history(monkeypatch):
    import pytest
    from unittest.mock import Mock
    from app.modules.coffee import service
    db, actor, audit = Mock(), Mock(), Mock()
    monkeypatch.setattr(service, "write_audit_log", audit)
    item = service.Item(id=1, is_active=True)
    db.scalar.side_effect = [item, True]
    with pytest.raises(service.AppError):
        service.delete_item(db, 1, 1, actor)
    assert item.is_active
    db.commit.assert_not_called()
    db.scalar.side_effect = lambda stmt: item if "FOR UPDATE" in str(stmt) else False
    service.delete_item(db, 1, 1, actor)
    assert not item.is_active
    audit.assert_called_once()
    db.commit.assert_called_once()


def test_item_import_preserves_barcode_and_uses_it_as_fallback_sku():
    result = parse_items("条形码,货品名称\n001234,咖啡\n".encode("utf-8"), "items.csv")
    assert result == [{"row": 2, "barcode": "001234", "name": "咖啡", "sku": "001234",
                       "unit": "", "type_label": "", "archive_fields": {}}]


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
        {"row": 2, "barcode": "000123", "name": "咖啡", "sku": "ABC",
         "unit": "", "type_label": "", "archive_fields": {}}]


def test_consumable_without_barcode_uses_explicit_code():
    assert parse_items("耗材编码,耗材名称\nBOX001,包装盒\n".encode(), "items.csv", allow_missing_barcode=True) == [
        {"row": 2, "barcode": "", "name": "包装盒", "sku": "BOX001",
         "unit": "", "type_label": "", "archive_fields": {}}]


def test_consumable_piece_alias(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from app.modules.coffee import item_import as imp
    db = Mock()
    monkeypatch.setattr(imp.service, "_get_entity_and_minor", lambda *_: None)
    monkeypatch.setattr(imp.service, "_get_uom_map", lambda *_: {"pcs": 0, "box": 0})
    db.scalars.side_effect = [[], [SimpleNamespace(name="只", code="pcs")]]
    data = "编码,名称,单位\nHC-001,包装盒,个\nHC-002,包装袋,未知\n".encode()
    rows = imp.import_archive(db, None, data, "items.csv", 1, "consumable", "box", False)["rows"]
    assert (rows[0]["status"], rows[0]["uom_code"]) == ("new", "pcs")
    assert rows[1]["status"] == "invalid"
