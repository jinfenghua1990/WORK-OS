from decimal import Decimal
from types import SimpleNamespace

from scripts.plan_lemon_invoice_reconciliation import compare_lines


def test_duplicate_lines_and_missing_fund_are_reported():
    row = {"ename": "服务", "金额": "100.00", "税额": "6.00", "taxRateText": "6%"}
    fund = {"ename": "民航发展基金", "金额": "50.00", "税额": "0.00", "taxRateText": "0%"}
    local = SimpleNamespace(item_name="服务", amount_excl_tax=Decimal("100"),
                            tax_amount=Decimal("6"), tax_rate=Decimal(".06"))
    diff = compare_lines([row, row, fund], [local])
    assert len(diff["cloud_only"]) == 2
    assert not diff["local_only"]


def test_unknown_rate_is_not_zero_rate():
    row = {"ename": "服务", "金额": "100", "税额": "0", "taxRateText": "免税"}
    local = SimpleNamespace(item_name="服务", amount_excl_tax=Decimal("100"),
                            tax_amount=Decimal("0"), tax_rate=Decimal("0"))
    diff = compare_lines([row], [local])
    assert diff["cloud_only"] and diff["local_only"]
