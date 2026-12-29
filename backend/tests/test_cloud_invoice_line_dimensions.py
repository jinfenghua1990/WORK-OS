from decimal import Decimal
from types import SimpleNamespace

from app.modules.tax_integration.cloud_invoice_import import extract_line_dimensions, normalize
from app.modules.tax_integration.cloud_invoice_line_backfill import (
    canonical_from_acc_row,
    canonical_from_snapshot_line,
    plan_invoice_backfill,
)


def _input_header(**overrides):
    header = {
        "发票状态": "正常",
        "开票日期": "2026-12-29",
        "供应商名称": "红盒子（上海）实业有限公司",
        "发票种类": "数电发票（增值税专用发票）",
        "发票代码": "",
        "合计金额": "8360.18",
        "合计税额": "1086.82",
        "价税合计": "9447.00",
    }
    header.update(overrides)
    return header


def _input_entry(**overrides):
    row = {
        "发票号码": "26312000008460134986",
        "开票日期": "2026-12-29",
        "ename": "*焙烤食品*【旗舰店】glico/格力高轻松小熊194g联名百力滋复古黄油味送礼",
        "taxRateText": "13%",
        "金额": "8,360.18",
        "税额": "1,086.82",
        "model": "",
        "unit": "份",
        "quality": 70.0,
        "price": 119.43109987,
    }
    row.update(overrides)
    return row


def _local_line(**overrides):
    row = {
        "line_no": 1,
        "item_name": "*焙烤食品*【旗舰店】glico/格力高轻松小熊194g联名百力滋复古黄油味送礼",
        "spec": None,
        "unit": None,
        "quantity": None,
        "unit_price": None,
        "amount_excl_tax": Decimal("8360.18"),
        "tax_amount": Decimal("1086.82"),
    }
    row.update(overrides)
    return SimpleNamespace(**row)


def test_normalize_maps_input_dimensions_and_preserves_price_precision():
    snapshot = normalize(1, "input", 202612, "26312000008460134986", _input_header(), [_input_entry()])
    line = snapshot["lines"][0]
    assert line["unit"] == "份"
    assert line["quantity"] == "70"
    assert line["unit_price"] == "119.43109987"
    assert "spec" not in line  # empty model is omitted rather than stored as placeholder


def test_normalize_maps_output_dimensions():
    header = {
        "发票状态": "正常",
        "开票日期": "2026-12-29",
        "客户名称": "深圳春晓花开科技有限公司",
        "发票种类": "数电发票（增值税专用发票）",
        "发票代码": "",
        "合计金额": "146.02",
        "合计税额": "18.98",
        "价税合计": "165.00",
    }
    entry = {
        "发票号码": "23332000000013882708",
        "开票日期": "2026-12-29",
        "ename": "*软饮料*TASIMO 胶囊咖啡",
        "taxRateText": "13%",
        "金额": "146.02",
        "税额": "18.98",
        "规格型号": "16杯/盒",
        "单位": "件",
        "数量": 3.0,
        "price": 48.67333333,
    }
    snapshot = normalize(1, "output", 202612, "23332000000013882708", header, [entry])
    line = snapshot["lines"][0]
    assert line["spec"] == "16杯/盒"
    assert line["unit"] == "件"
    assert line["quantity"] == "3"
    assert line["unit_price"] == "48.67333333"


def test_dimensions_filter_date_like_toll_values():
    dims, reasons = extract_line_dimensions(
        {"model": "沪AAQ0877", "unit": "客车", "quality": 20220905.0, "price": 20220915.0},
        amount_excl_tax=Decimal("12.06"),
        tax_amount=Decimal("0.36"),
    )
    assert dims["spec"] == "沪AAQ0877"
    assert dims["unit"] == "客车"
    assert dims["quantity"] is None
    assert dims["unit_price"] is None
    assert "quantity_date_like_value" in reasons
    assert "unit_price_date_like_value" in reasons


def test_dimensions_filter_non_numeric_and_placeholder_values():
    dims, reasons = extract_line_dimensions(
        {"model": "--", "unit": "—", "quality": "abc", "price": ""},
        amount_excl_tax=Decimal("100.00"),
        tax_amount=Decimal("13.00"),
    )
    assert dims == {"spec": None, "unit": None, "quantity": None, "unit_price": None}
    assert "quantity_non_numeric" in reasons


def test_dimensions_drop_inconsistent_quantity_price_pair():
    dims, reasons = extract_line_dimensions(
        {"unit": "份", "quality": 2, "price": 999.99},
        amount_excl_tax=Decimal("100.00"),
        tax_amount=Decimal("13.00"),
    )
    assert dims["unit"] == "份"
    assert dims["quantity"] is None
    assert dims["unit_price"] is None
    assert "qty_price_amount_mismatch" in reasons


def test_dimensions_accept_tax_inclusive_product():
    dims, reasons = extract_line_dimensions(
        {"unit": "盒", "quantity": 10, "unitPrice": 11.3},
        amount_excl_tax=Decimal("100.00"),
        tax_amount=Decimal("13.00"),
    )
    assert dims["quantity"] == "10"
    assert dims["unit_price"] == "11.3"
    assert reasons == []


def test_backfill_plan_matches_and_only_fills_empty_fields():
    local = _local_line()
    cloud = [canonical_from_acc_row(_input_entry())]
    plan = plan_invoice_backfill([local], cloud)
    assert plan["status"] == "planned"
    updates = plan["plans"][0]["updates"]
    assert updates == {"unit": "份", "quantity": "70", "unit_price": "119.43109987"}
    # Simulate apply; second run is idempotent.
    for field, value in updates.items():
        setattr(local, field, value)
    again = plan_invoice_backfill([local], cloud)
    assert again["status"] == "skipped"
    assert again["reason"] == "no_missing_fields"


def test_backfill_plan_never_overwrites_existing_values():
    local = _local_line(unit="原单位", quantity=Decimal("1"))
    cloud = [canonical_from_acc_row(_input_entry())]
    plan = plan_invoice_backfill([local], cloud)
    updates = plan["plans"][0]["updates"]
    assert "unit" not in updates
    assert "quantity" not in updates
    assert updates == {"unit_price": "119.43109987"}


def test_backfill_plan_skips_mismatched_lines():
    cloud = [canonical_from_acc_row(_input_entry())]
    name_mismatch = plan_invoice_backfill([_local_line(item_name="其他商品")], cloud)
    assert name_mismatch["reason"] == "line_name_mismatch"
    amount_mismatch = plan_invoice_backfill([_local_line(amount_excl_tax=Decimal("1.00"))], cloud)
    assert amount_mismatch["reason"] == "line_amount_mismatch"
    count_mismatch = plan_invoice_backfill([_local_line(), _local_line(line_no=2)], cloud)
    assert count_mismatch["reason"] == "line_count_mismatch"


def test_backfill_plan_reports_no_cloud_dimensions():
    cloud = [canonical_from_snapshot_line({
        "item_name": _local_line().item_name,
        "amount_excl_tax": "8360.18",
        "tax_amount": "1086.82",
    })]
    plan = plan_invoice_backfill([_local_line()], cloud)
    assert plan["status"] == "skipped"
    assert plan["reason"] == "cloud_has_no_dimensions"
