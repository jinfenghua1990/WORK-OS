from decimal import Decimal

import pytest

from app.modules.coffee.finance_recon_service import personal_payment_status


@pytest.mark.parametrize(
    "personal,payer_known,expected,settled,result",
    [
        (False, False, "100", "0", "unknown"),
        (False, True, "100", "0", "not_required"),
        (True, True, "100", "0", "unpaid"),
        (True, True, "100", "60", "partial"),
        (True, True, "100", "100", "paid"),
        (True, False, None, "60", "unknown"),
    ],
)
def test_personal_payment_status(personal, payer_known, expected, settled, result):
    assert personal_payment_status(
        is_personal=personal, payer_known=payer_known,
        expected_amount=Decimal(expected) if expected is not None else None,
        settled_amount=Decimal(settled),
    ) == result
