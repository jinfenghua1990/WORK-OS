from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.core.errors import AppError
from app.modules.coffee.order_reference import contains_order_reference
from app.modules.coffee.service import sales_dispatch_qty


@pytest.mark.parametrize("note, order_no, expected", [
    ("采购订单：123456，已付", "123456", True),
    ("订单123456付款", "123456", True),
    ("123456", "123456", True),
    ("订单1234567付款", "123456", False),
    ("订单9123456付款", "123456", False),
    ("订单A123456付款", "123456", False),
    ("订单123456-A付款", "123456", False),
    ("订单123456_A付款", "123456", False),
    ("订单 123-456 / 发票", "123-456", True),
    ("订单 123.456 / 发票", "123.456", True),
    ("订单 123X456 / 发票", "123.456", False),
    (None, "123456", False),
    ("采购123订单", "123", False),
    ("订单123456", "", False),
])
def test_exact_order_reference(note, order_no, expected):
    assert contains_order_reference(note, order_no) is expected


@pytest.mark.parametrize("status, raw, actual, expected", [
    ("已完成", {}, "0", "0"),
    ("发货在途", {}, "0", "0"),
    ("已完成", {"实际出库数量": "0"}, "0", "0"),
    ("已完成", {"实际出库数量": "2"}, "2", "2"),
    ("已完成", {}, "5", "5"),
])
def test_sales_dispatch_only_confirmed_quantity(status, raw, actual, expected):
    order = SimpleNamespace(order_no="SO-1234", order_status=status, raw_31_json=raw)
    line = SimpleNamespace(qty=Decimal("5"), actual_outbound_qty=Decimal(actual), line_no=1)
    assert sales_dispatch_qty(order, line) == Decimal(expected)


@pytest.mark.parametrize("actual", ["-1", "6"])
def test_impossible_outbound_quantities_rejected(actual):
    order = SimpleNamespace(order_no="SO-1234")
    line = SimpleNamespace(qty=Decimal("5"), actual_outbound_qty=Decimal(actual), line_no=1)
    with pytest.raises(AppError):
        sales_dispatch_qty(order, line)
