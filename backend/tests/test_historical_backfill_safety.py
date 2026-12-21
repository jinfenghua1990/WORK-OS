from decimal import Decimal

import pytest

from app.core.errors import AppError
from app.modules.tax_integration.historical_backfill import account_identity_issues, _normalize_line_amounts


def test_account_identity_requires_matching_active_subject():
    rows = [{"lines": [{"subject_code": "5602", "subject_name": "管理费用"},
                       {"subject_code": "1002", "subject_name": "银行存款"}]}]
    accounts = {"5602": (1, "5602", "管理费用", True), "1002": (2, "1002", "库存现金", True)}
    assert account_identity_issues(rows, accounts) == ["1002"]
    accounts["5602"] = (1, "5602", "管理费用", False)
    assert account_identity_issues(rows, accounts) == ["1002", "5602"]


def test_red_amount_preserves_four_decimal_net():
    debit, credit, flipped = _normalize_line_amounts("-12.3456", "0")
    assert flipped and debit == 0 and credit == Decimal("12.3456")
    with pytest.raises(AppError):
        _normalize_line_amounts("1.12345", "0")
