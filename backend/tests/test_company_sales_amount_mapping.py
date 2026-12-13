from decimal import Decimal

from app.modules.coffee.service import _source_order_amount, _source_sales_line_amount


def test_company_allocation_is_not_consumer_paid_or_original_amount():
    amount = _source_sales_line_amount({"分摊后金额": "13.46", "金额": "13.90", "实付金额": "11.46"}, {"amount_normalized": "13.90"}, 2)
    assert amount == Decimal("13.46")
    assert _source_order_amount({"订单实付金额": "11.46"}, amount, 2) == amount


def test_explicit_order_amount_is_authoritative_and_preserves_zero_and_negatives():
    assert _source_order_amount({"订单金额": "0", "订单实付金额": "11.46"}, Decimal("13.90"), 2) == 0
    assert _source_sales_line_amount({"分摊后金额": 0, "金额": "13.90"}, {}, 2) == 0
    assert _source_sales_line_amount({"分摊后金额": "-2.00", "金额": "13.90"}, {}, 2) == -2
