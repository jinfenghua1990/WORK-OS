from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.core.errors import AppError
from app.modules.coffee.schemas import InventoryOutboundRequest, SalesDispatchBatchRequest
from app.modules.coffee.service import dispatch_sales_orders, outbound_inventory
from app.modules.tax_integration.voucher_push import _money


def test_money_uses_round_half_up_like_system_precision():
    assert _money(Decimal("0.005")) == "0.01"
    assert _money(Decimal("2.675")) == "2.68"
    assert _money(Decimal("-0.005")) == "-0.01"
    assert _money(None) == "0.00"


def test_outbound_and_dispatch_reject_allow_negative_true_before_touching_db():
    for call, payload_cls in (
        (outbound_inventory, InventoryOutboundRequest),
        (dispatch_sales_orders, SalesDispatchBatchRequest),
    ):
        with pytest.raises(AppError) as exc:
            call(None, SimpleNamespace(allow_negative=True), None)
        assert exc.value.code == "NEGATIVE_STOCK_DISABLED"
        assert exc.value.status_code == 422
        assert payload_cls.model_fields["allow_negative"].default is False
