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

@pytest.mark.parametrize("status", ["ignored", "claimed_transfer", "reversed"])
def test_invalid_payment_or_reversed_receipt_cannot_be_linked(status):
    from types import SimpleNamespace as Row
    from unittest.mock import Mock
    from app.core.errors import AppError
    from app.modules.coffee.finance_recon_service import create_manual_finance_link
    from app.modules.coffee.schemas import FinanceLinkCreateRequest

    db = Mock()
    db.get.return_value = Row(entity_id=1, purchase_source_id=2, status=status,
                              direction="out", claim_status=status)
    req = FinanceLinkCreateRequest(link_kind="bank_tx", target_id=3,
                                   goods_receipt_id=4 if status == "reversed" else None)
    with pytest.raises(AppError) as exc:
        create_manual_finance_link(db, Row(id=2, entity_id=1), req, Row(roles={"owner"}))
    assert exc.value.code == ("RECEIPT_MISMATCH" if status == "reversed" else "TARGET_NOT_FOUND")
    db.commit.assert_not_called()


def test_release_requires_nonblank_reason():
    from types import SimpleNamespace as Row
    from app.core.errors import AppError
    from app.modules.coffee.finance_recon_service import release_finance_link

    with pytest.raises(AppError) as exc:
        release_finance_link(None, Row(id=1), 1, "   ", Row(roles={"owner"}))
    assert exc.value.code == "RELEASE_REASON_REQUIRED"
