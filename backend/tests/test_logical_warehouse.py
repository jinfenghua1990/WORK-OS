from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from app.core.errors import AppError
from app.modules.coffee.service import check_receiving_warehouse, validate_item_warehouse, default_receiving_warehouse_id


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

@pytest.mark.parametrize("item_type, rows, expected, warehouse_name", [
    ("finished", [22], 22, "B2C-常州仓"),
    ("gift", [22], 22, "B2C-常州仓"),
    ("consumable", [33], 33, "B2C-河北工厂仓"),
    ("finished", [], None, "B2C-常州仓"),
    ("consumable", [33, 44], None, "B2C-河北工厂仓"),
    ("unknown", [], None, None),
])
def test_default_receiving_warehouse_requires_unique_active_same_entity(item_type, rows, expected, warehouse_name):
    class FakeDB:
        def scalars(self, stmt):
            sql = str(stmt.compile(compile_kwargs={"literal_binds": True}))
            assert "warehouses.entity_id = 9" in sql
            assert "warehouses.is_active IS true" in sql
            assert warehouse_name in sql
            return rows

    assert default_receiving_warehouse_id(FakeDB(), 9, item_type) == expected
