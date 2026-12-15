import type {CoffeeItemDTO, WarehouseDTO} from "../../shared/api/coffee";

export function receivingId(item: CoffeeItemDTO, warehouses: WarehouseDTO[]) {
  if (item.logical_warehouse_id !== undefined) return item.logical_warehouse_id ?? undefined;
  // Older production API lacks the field. Never infer an explicit null or another entity.
  if (item.entity_id !== 1) return undefined;
  const name = item.item_type === "consumable" ? "B2C-河北工厂仓" : "B2C-常州仓";
  const matches = warehouses.filter(w => w.entity_id === item.entity_id && w.is_active && w.name === name);
  return matches.length === 1 ? matches[0].id : undefined;
}
