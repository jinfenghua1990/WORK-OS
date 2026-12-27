from decimal import Decimal as D
import pytest
from app.modules.coffee.receipt_service import _import_line_cost, _normalize_procurement_rows


@pytest.mark.parametrize("key", ["采购总金额", "入库金额", "总金额", "订单金额"])
@pytest.mark.parametrize("base", [{}, {"采购订单号": "A", "耗材编码": "B"}])
def test_import_ignores_price(key, base):
    row = _normalize_procurement_rows([{**base, key: "4760", "入库数量": "500",
        "采购单价": "8.50", "单价": "95.20"}])[0]
    assert _import_line_cost(row, D(row["入库数量"])) == (D("4760"), D("9.52"))


def test_import_requires_total():
    with pytest.raises(ValueError):
        _import_line_cost({"单价": "9"}, D(1))
    assert _import_line_cost({"总金额": "0"}, D(1)) == (0, 0)
    assert _import_line_cost({"总金额": "255.19"}, D(336))[1] == D("0.759494")


def test_receipt_never_assigns_multiple_orders_to_first_source():
    from app.modules.coffee.receipt_service import _receipt_order_numbers
    from app.core.errors import AppError
    a = {"1688采购订单": "A"}
    b = {"1688采购订单": "B"}
    assert _receipt_order_numbers("R", [a, a]) == ["A"]
    assert _receipt_order_numbers("R", [a, b], existing=True) == ["A", "B"]
    for rows in ([a, b], [a, {}]):
        with pytest.raises(AppError) as exc:
            _receipt_order_numbers("R", rows)
        assert exc.value.code == "AMBIGUOUS_PURCHASE_SOURCE"


def test_order_day_priority_and_explicit_payment():
    from types import SimpleNamespace
    from datetime import date
    from app.modules.coffee.receipt_service import _correct_order_day
    row = _normalize_procurement_rows([{"订单日期":"2026-05-01", "下单时间":"2026-05-02",
                                      "采购订单号":"P", "入库时间":"2026-06-01"}])[0]
    assert row["下单时间"] == "2026-05-01"
    assert row["入库日期"] == "2026-06-01"
    src = SimpleNamespace(order_date=None, paid_at=None, note="ERP导入 P")
    _correct_order_day(src, date(2026, 5, 1))
    assert src.paid_at is None
    assert src.order_date == date(2026, 5, 1)
    src.paid_at = date(2026, 5, 3)
    _correct_order_day(src, date(2026, 5, 2))
    assert src.paid_at == date(2026, 5, 3)
