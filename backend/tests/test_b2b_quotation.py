from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from app.modules.coffee.b2b import QuoteInput, snapshot


def test_quote_snapshot_uses_catalog_and_decimal_totals():
    db = Mock()
    db.get.side_effect = [
        SimpleNamespace(id=1, name="销售主体", is_active=True, base_currency="CNY"),
        SimpleNamespace(name="客户", is_active=True, party_roles=["customer"]),
    ]
    db.scalars.return_value = [SimpleNamespace(id=3, sku_code="SKU", name="咖啡", uom_code="pcs")]
    payload = QuoteInput(entity_id=1, customer_id=2, quote_date=date(2026, 12, 17),
                         lines=[{"item_id": 3, "boxes": 2, "units_per_box": 20, "unit_price": "40.50"}])
    result = snapshot(db, payload)
    assert Decimal(result["total"]) == Decimal("1620.00")
    assert result["lines"][0]["sku_code"] == "SKU"


def test_quote_rejects_invalid_quantities():
    with pytest.raises(ValidationError):
        QuoteInput(entity_id=1, customer_id=2, quote_date=date.today(),
                   lines=[{"item_id": 3, "boxes": 0, "units_per_box": 20, "unit_price": "1"}])
