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
