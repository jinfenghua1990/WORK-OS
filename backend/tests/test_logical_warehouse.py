from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from app.core.errors import AppError
from app.modules.coffee.service import check_receiving_warehouse, validate_item_warehouse


@pytest.mark.parametrize("assigned,selected,accept", [(2,2,True),(2,3,False),(None,2,False)])
def test_receiving_warehouse(assigned, selected, accept):
    item = SimpleNamespace(sku_code="TEST", logical_warehouse_id=assigned)
    if accept:
        check_receiving_warehouse(item, selected)
    else:
        with pytest.raises(AppError):
            check_receiving_warehouse(item, selected)


@pytest.mark.parametrize("entity,active", [(1,False),(2,True)])
def test_invalid_assignment(entity, active):
    db = Mock()
    db.get.return_value = SimpleNamespace(entity_id=entity, is_active=active)
    with pytest.raises(AppError):
        validate_item_warehouse(db, 1, 2)
