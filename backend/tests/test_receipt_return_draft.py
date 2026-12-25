from unittest.mock import MagicMock, patch

import pytest

from app.core.errors import AppError
from app.modules.coffee.models import GoodsReceipt
from app.modules.coffee.receipt_service import return_direct_goods_receipt_to_draft


def test_reversal_retains_original_receipt_as_draft():
    receipt = GoodsReceipt(id=12, receipt_no="RK-12", status="reversed")
    receipt.confirmed_by = 4
    receipt.reversed_by = 4
    db, actor = MagicMock(), MagicMock()
    with patch("app.modules.coffee.receipt_service._reverse_direct_goods_receipt_stock", return_value=receipt), \
         patch("app.modules.coffee.receipt_service.write_audit_log") as audit, \
         patch("app.modules.coffee.receipt_service.serialize_direct_goods_receipts", return_value=["draft"]):
        result = return_direct_goods_receipt_to_draft(db, 12, "纠正日期", actor)
    assert result == "draft"
    assert receipt.status == "draft"
    assert receipt.id == 12
    assert receipt.confirmed_by is None
    assert receipt.reversed_by is None
    audit.assert_called_once()
    db.commit.assert_called_once()


def test_invalid_reversal_does_not_commit():
    db, actor = MagicMock(), MagicMock()
    with patch("app.modules.coffee.receipt_service._reverse_direct_goods_receipt_stock", return_value=object()):
        with pytest.raises(AppError):
            return_direct_goods_receipt_to_draft(db, 12, "纠正日期", actor)
    db.commit.assert_not_called()
