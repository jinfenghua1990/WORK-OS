"""Preview and atomically import item master data; never adjust stock or cost."""
from io import BytesIO
import csv
from io import StringIO
import logging
from sqlalchemy import select, func
from openpyxl import load_workbook
from app.core.errors import AppError
from app.core.config import get_settings
from app.core.storage import get_storage_backend
from app.modules.coffee import service
from app.modules.coffee.models import Item
from app.modules.coffee.schemas import ItemCreateRequest
from app.modules.evidence import service as evidence
from app.modules.evidence.models import EvidenceLink

logger = logging.getLogger(__name__)

BARCODE = ("条形码", "条码", "barcode", "商品条码", "货品条码")
NAME = ("货品名称", "名称", "商品名称", "耗材名称", "name")
SKU = ("SKU", "SKU编码", "货品编码", "货品编号", "耗材编码", "耗材编号", "sku_code", "编码")
ARCHIVE_FIELDS = ("品类", "财务分类", "税务代码", "曾用条形码", "关联耗材编号", "关联正品编号", "关联正品编号名称", "曾用编号")

def parse_items(data, filename, *, allow_missing_barcode=False):
    if not data:
        raise AppError("ITEM_IMPORT_EMPTY", "文件为空", status_code=422)
    try:
        if filename.lower().endswith(".xlsx"):
            wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
            try:
                def value(c):
                    if c.value is None:
                        return ""
                    if isinstance(c.value, int) and c.number_format and set(c.number_format) == {"0"}:
                        return str(c.value).zfill(len(c.number_format))
                    if isinstance(c.value, float) and c.value.is_integer():
                        return str(int(c.value))
                    return str(c.value).strip()
                table = [[value(c) for c in row] for row in wb.active.iter_rows()]
            finally:
                wb.close()
        elif filename.lower().endswith(".csv"):
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("gb18030")
            table = list(csv.reader(StringIO(text)))
        else:
            raise ValueError("仅支持 XLSX 或 CSV")
    except Exception as exc:
        raise AppError("ITEM_IMPORT_FORMAT", "无法读取货品档案，请使用 XLSX 或 CSV", status_code=422) from exc
    table = [[str(c).strip() for c in row] for row in table if any(str(c).strip() for c in row)]
    if not table or len(table) < 2 or len(table) > 5001:
        raise AppError("ITEM_IMPORT_ROWS", "请提供 1 至 5000 条货品记录（含表头）", status_code=422)
    header = table[0]
    def index(choices):
        return next((header.index(c) for c in choices if c in header), None)
    b, n, s = index(BARCODE), index(NAME), index(SKU)
    if n is None or (b is None and (not allow_missing_barcode or s is None)):
        raise AppError("ITEM_IMPORT_HEADER", "文件须包含名称及条形码（耗材可使用耗材编码）", status_code=422)
    def get(row, i):
        return row[i] if i is not None and i < len(row) else ""
    ui, ti = index(("单位", "计量单位", "uom_code")), index(("类型", "货品类型"))
    fields = {key: index((key,)) for key in ARCHIVE_FIELDS}
    return [{"row": i, "barcode": get(row,b), "name": get(row,n),
             "sku": get(row,s) or get(row,b), "unit": get(row,ui), "type_label": get(row,ti),
             "archive_fields": {key:get(row,col) for key,col in fields.items() if get(row,col)}}
            for i,row in enumerate(table[1:],2)]

def import_archive(db, actor, data, filename, entity_id, item_type, uom_code, confirm):
    service._get_entity_and_minor(db, entity_id)
    uom_map = service._get_uom_map(db)
    if item_type not in ("finished","consumable") or uom_code not in uom_map:
        raise AppError("ITEM_IMPORT_SETTINGS", "请选择有效的货品类型及单位", status_code=422)
    if confirm:
        db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended("coffee:item-import:" + str(entity_id), 0))))
    existing = list(db.scalars(select(Item).where(Item.entity_id == entity_id)))
    sku_map = {x.sku_code: x for x in existing}
    barcode_map = {}
    for x in existing:
        if x.barcode and x.is_active and (x.item_type == "consumable") == (item_type == "consumable"):
            barcode_map.setdefault(x.barcode, []).append(x)
    seen = {}
    seen_skus = set()
    rows = parse_items(data, filename, allow_missing_barcode=item_type=="consumable")
    from app.modules.foundation.models import Uom
    units = list(db.scalars(select(Uom).where(Uom.is_active == True)))
    unit_names = {u.name: u.code for u in units}
    unit_codes = {u.code for u in units}
    if "pcs" in unit_codes:
        unit_names.setdefault("个", "pcs")
    type_labels = {"finished": "正品", "consumable": "耗材"}
    for row in rows:
        b,n,s = row["barcode"],row["name"],row["sku"]
        raw_unit = row["unit"]
        row["uom_code"] = (unit_names.get(raw_unit) or (raw_unit.lower() if raw_unit.lower() in unit_codes else "")) if raw_unit else uom_code
        row["reason"] = ""
        if not row["uom_code"]:
            status = "invalid"
            row["reason"] = "单位未建档：" + raw_unit
        elif row["type_label"] and row["type_label"] not in (type_labels[item_type], item_type):
            status = "invalid"
            row["reason"] = "货品类型与所选类型不一致"
        elif len(row["archive_fields"].get("品类", "")) > 64:
            status = "invalid"
            row["reason"] = "品类超过长度限制"
        elif (not b and item_type!="consumable") or not n or not s or len(b)>64 or len(s)>64 or len(n)>255:
            status = "invalid"
            row["reason"] = "编码、名称或条码缺失或超长"
        elif (b or s) in seen:
            status = "duplicate" if seen[b or s] == (s,n) else "conflict"
        elif s in sku_map or b in barcode_map:
            match = sku_map.get(s)
            matches = barcode_map.get(b,[])
            if match and match.is_active and match.name == n and match.item_type == item_type and match.barcode == b and match.uom_code == row["uom_code"] and all(x.id == match.id for x in matches):
                status = "duplicate"
            elif not match and len(matches)==1 and matches[0].name == n and matches[0].item_type == item_type:
                status = "duplicate"
            else:
                status = "conflict"
        elif s in seen_skus:
            status = "conflict"
        else:
            status = "new"
        seen.setdefault(b or s,(s,n))
        seen_skus.add(s)
        row["status"] = status
    counts = {k:sum(r["status"] == k for r in rows) for k in ("new","duplicate","conflict","invalid")}
    result = {"rows":rows, "counts":counts, "imported":0}
    if not confirm:
        return result
    if counts["invalid"] or counts["conflict"]:
        raise AppError("ITEM_IMPORT_CONFLICT", "存在无效行或编码冲突，修改文件后重新预览；未写入货品", status_code=422)
    if not counts["new"]:
        return result
    settings = get_settings()
    storage = get_storage_backend(settings)
    if settings.app_env == "production" and storage.backend_name != "r2":
        raise AppError("R2_REQUIRED", "正式环境必须归档至 R2", status_code=409)
    category = "consumable_archive" if item_type == "consumable" else "item_archive"
    original, deduplicated = evidence.archive_evidence_file(
        db, storage, data=data, filename=filename, content_type="application/octet-stream",
        file_category=category, entity_id=entity_id, actor=actor,
        period_metadata={"period_code":None,"period_source":"master_data"}, commit=False)
    try:
        if original.file_category != category or original.entity_id != entity_id:
            raise AppError("ITEM_IMPORT_SOURCE_CONFLICT", "相同文件已归档至其他主体或分类", status_code=409)
        warehouse_id = service.default_receiving_warehouse_id(db, entity_id, item_type)
        created_items = []
        for row in rows:
            if row["status"] != "new":
                continue
            item = service.create_item(db, ItemCreateRequest(entity_id=entity_id,sku_code=row["sku"],
                barcode=row["barcode"],name=row["name"],item_type=item_type,uom_code=row["uom_code"],
                category=row["archive_fields"].get("品类", ""),
                logical_warehouse_id=warehouse_id, packaging_mode="none"), actor, commit=False)
            item.archive_fields = row["archive_fields"]
            created_items.append(item)
            db.add(EvidenceLink(evidence_file_id=original.id,target_type="coffee_item",
                                target_id=str(item.id),relation_role="item_archive_source",created_by=actor.id))
        db.flush()
        for item in created_items:
            service.sync_item_packaging_bom_from_archive(db, item, actor)
        db.commit()
    except Exception:
        db.rollback()
        if not deduplicated:
            try:
                storage.delete_object(original.object_key)
            except Exception:
                logger.warning("Failed to delete orphaned item-import object %s after rollback", original.object_key, exc_info=True)
        raise
    return {**result,"imported":counts["new"],"evidence_file_id":original.id}
