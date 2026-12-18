"""Preview and atomically import warehouse master data; never adjust stock or cost."""
from io import BytesIO
import csv
import json
from io import StringIO
from sqlalchemy import select, func
from openpyxl import load_workbook
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from app.core.errors import AppError
from app.core.config import get_settings
from app.core.storage import get_storage_backend
from app.modules.coffee import service
from app.modules.coffee.models import Warehouse
from app.modules.coffee.schemas import WarehouseCreateRequest
from app.modules.evidence import service as evidence
from app.modules.evidence.models import EvidenceLink

CODE = ("仓库编码", "编码", "仓库编号", "仓库代码", "code", "warehouse_code")
NAME = ("仓库名称", "名称", "仓库名", "name", "warehouse_name")
TYPE = ("仓库类型", "类型", "type", "warehouse_type")
SELLABLE = ("可售库存", "可售", "是否可售", "sellable", "is_sellable")
NOTE = ("备注", "说明", "note", "remark")
PROFILE_FIELDS = {
    "国家代码": "countryCode", "省份": "province", "城市": "city", "详细地址": "address",
    "邮政编码": "zipCode", "联系人": "contactName", "联系电话": "contactPhone",
    "履约能力": "businessTypes", "库存策略": "inventoryStrategy", "优先级": "priority",
}
PROFILE_PREFIX = "ALSVID-WH-V1:"
EXPORT_HEADERS = ["仓库编码", "仓库名称", "仓库类型", "可售库存", "状态", *PROFILE_FIELDS, "备注", "原件归档编号"]


def warehouse_workbook(db, entity_id):
    service._get_entity_and_minor(db, entity_id)
    wb = Workbook()
    sheet = wb.active
    sheet.title = "仓库档案"
    sheet.append(EXPORT_HEADERS)
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="28766D")
    warehouses = db.scalars(select(Warehouse).where(Warehouse.entity_id == entity_id).order_by(Warehouse.code)).all()
    for wh in warehouses:
        profile = {}
        note = wh.note or ""
        if note.startswith(PROFILE_PREFIX):
            try:
                profile = json.loads(note[len(PROFILE_PREFIX):])
                note = profile.get("note", "")
            except (ValueError, AttributeError):
                profile = {}
        values = []
        for key in PROFILE_FIELDS.values():
            value = profile.get(key, "")
            values.append("、".join(value) if isinstance(value, list) else value)
        links = db.scalars(select(EvidenceLink).where(
            EvidenceLink.target_type == "coffee_warehouse", EvidenceLink.target_id == str(wh.id),
            EvidenceLink.relation_role == "warehouse_archive_source")).all()
        sheet.append([wh.code, wh.name, wh.warehouse_type, "是" if wh.is_sellable else "否",
                      "启用" if wh.is_active else "停用", *values, note,
                      ",".join(str(link.evidence_file_id) for link in links)])
        # Keep user-provided strings as text, including values starting with '='.
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
    sheet.freeze_panes = "C2"
    sheet.auto_filter.ref = sheet.dimensions
    for column in sheet.columns:
        sheet.column_dimensions[column[0].column_letter].width = min(45, max(15, max(len(str(c.value or "")) for c in column) + 3))
    output = BytesIO()
    wb.save(output)
    return output.getvalue()

# 表头值 -> 系统 warehouse_type
TYPE_ALIASES = {
    "owned": "owned", "自有仓": "owned", "自有": "owned", "自营仓": "owned",
    "factory": "factory", "工厂代管仓": "factory", "工厂仓": "factory", "代管仓": "factory", "工厂": "factory",
    "consignment": "consignment", "寄售仓": "consignment", "寄售": "consignment",
    "b2c": "b2c", "电商仓": "b2c", "电商": "b2c", "b2c仓": "b2c",
}
TRUE_WORDS = {"是", "y", "yes", "true", "1", "可售", "√", "✓"}
FALSE_WORDS = {"否", "n", "no", "false", "0", "不可售", "-", "—"}


def _cell_text(c):
    if c.value is None:
        return ""
    if isinstance(c.value, int) and c.number_format and set(c.number_format) == {"0"}:
        return str(c.value).zfill(len(c.number_format))
    if isinstance(c.value, float) and c.value.is_integer():
        return str(int(c.value))
    return str(c.value).strip()


def parse_warehouses(data, filename):
    if not data:
        raise AppError("WAREHOUSE_IMPORT_EMPTY", "文件为空", status_code=422)
    try:
        if filename.lower().endswith(".xlsx"):
            wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
            try:
                table = [[_cell_text(c) for c in row] for row in wb.active.iter_rows()]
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
        raise AppError("WAREHOUSE_IMPORT_FORMAT", "无法读取仓库档案，请使用 XLSX 或 CSV", status_code=422) from exc
    table = [[str(c).strip() for c in row] for row in table if any(str(c).strip() for c in row)]
    if not table or len(table) < 2 or len(table) > 5001:
        raise AppError("WAREHOUSE_IMPORT_ROWS", "请提供 1 至 5000 条仓库记录（含表头）", status_code=422)
    header = [str(c).strip() for c in table[0]]

    def index(choices):
        return next((header.index(c) for c in choices if c in header), None)

    ci, ni = index(CODE), index(NAME)
    if ci is None or ni is None:
        raise AppError("WAREHOUSE_IMPORT_HEADER", "文件须包含仓库编码及仓库名称两列", status_code=422)
    ti, si, oi = index(TYPE), index(SELLABLE), index(NOTE)
    profile_indexes = {key: index((label,)) for label, key in PROFILE_FIELDS.items()}
    status_index = index(("状态",))

    def get(row, i):
        return row[i] if i is not None and i < len(row) else ""

    rows = []
    for i, row in enumerate(table[1:], 2):
        raw_type = get(row, ti)
        raw_sell = get(row, si)
        note = get(row, oi)
        profile = {key: get(row, idx) for key, idx in profile_indexes.items() if idx is not None and get(row, idx)}
        priority_invalid = False
        if profile:
            if "businessTypes" in profile:
                profile["businessTypes"] = [v.strip() for v in profile["businessTypes"].replace("，", ",").replace("、", ",").split(",") if v.strip()]
            if "priority" in profile:
                try:
                    profile["priority"] = int(profile["priority"])
                except ValueError:
                    priority_invalid = True
            profile["note"] = note
            note = PROFILE_PREFIX + json.dumps(profile, ensure_ascii=False, separators=(",", ":"))
        rows.append({
            "row": i,
            "code": get(row, ci).strip().upper(),
            "name": get(row, ni),
            "warehouse_type": TYPE_ALIASES.get(raw_type.strip().lower(), raw_type.strip()),
            "is_sellable": raw_sell,
            "note": note,
            "status_value": get(row, status_index),
            "_priority_invalid": priority_invalid,
        })
    return rows


def _resolve_sellable(raw, default=True):
    """Return (value, ok). Empty means use default."""
    text = str(raw).strip().lower()
    if not text:
        return default, True
    if text in TRUE_WORDS:
        return True, True
    if text in FALSE_WORDS:
        return False, True
    return default, False


def import_archive(db, actor, data, filename, entity_id, confirm):
    service._get_entity_and_minor(db, entity_id)
    if confirm:
        db.execute(select(func.pg_advisory_xact_lock(
            func.hashtextextended("coffee:warehouse-import:" + str(entity_id), 0))))
    existing = list(db.scalars(select(Warehouse).where(Warehouse.entity_id == entity_id)))
    code_map = {x.code.upper(): x for x in existing}
    seen = {}
    rows = parse_warehouses(data, filename)
    for row in rows:
        c, n = row["code"], row["name"]
        wtype = row["warehouse_type"]
        sellable, sellable_ok = _resolve_sellable(row["is_sellable"])
        row["is_sellable"] = sellable
        priority_invalid = bool(row.pop("_priority_invalid", False))
        sig = (n, wtype, sellable, row["note"], row["status_value"] != "停用")
        if not c or not n or len(c) > 48 or len(n) > 128 or len(row["note"]) > 4000 or row["status_value"] not in ("", "启用", "停用") or priority_invalid:
            status = "invalid"
        elif wtype not in ("owned", "factory", "consignment", "b2c"):
            status = "invalid"
        elif not sellable_ok:
            status = "invalid"
        elif c in seen:
            status = "duplicate" if seen[c] == sig else "conflict"
        elif c in code_map:
            match = code_map[c]
            status = "duplicate" if (match.name == n and match.warehouse_type == wtype
                                     and match.is_sellable == sellable and match.note == row["note"]
                                     and match.is_active == (row["status_value"] != "停用")) else "conflict"
        else:
            status = "new"
        seen.setdefault(c, sig)
        row["status"] = status
    counts = {k: sum(r["status"] == k for r in rows) for k in ("new", "duplicate", "conflict", "invalid")}
    result = {"rows": rows, "counts": counts, "imported": 0}
    if not confirm:
        return result
    if counts["invalid"] or counts["conflict"]:
        raise AppError("WAREHOUSE_IMPORT_CONFLICT", "存在无效行或编码冲突，修改文件后重新预览；未写入仓库", status_code=422)
    settings = get_settings()
    storage = get_storage_backend(settings)
    if storage.backend_name != "r2":
        raise AppError("R2_REQUIRED", "仓库原件必须归档至 R2", status_code=409)
    original, _ = evidence.archive_evidence_file(
        db, storage, data=data, filename=filename, content_type="application/octet-stream",
        file_category="warehouse_archive", entity_id=entity_id, actor=actor,
        period_metadata={"period_code": None, "period_source": "master_data"}, commit=False)
    if original.file_category != "warehouse_archive" or original.entity_id != entity_id:
        raise AppError("WAREHOUSE_IMPORT_SOURCE_CONFLICT", "相同文件已归档至其他主体或分类", status_code=409)
    linked = set()
    for row in rows:
        if row["status"] == "new":
            wh = service.create_warehouse(db, WarehouseCreateRequest(
                entity_id=entity_id, code=row["code"], name=row["name"],
                warehouse_type=row["warehouse_type"], is_sellable=row["is_sellable"],
                note=row["note"]), actor, commit=False)
            wh.is_active = row["status_value"] != "停用"
            code_map[row["code"]] = wh
        wh = code_map.get(row["code"])
        if wh is None or wh.id in linked:
            continue
        exists = db.scalar(select(EvidenceLink.id).where(
            EvidenceLink.evidence_file_id == original.id, EvidenceLink.target_type == "coffee_warehouse",
            EvidenceLink.target_id == str(wh.id), EvidenceLink.relation_role == "warehouse_archive_source"))
        if exists is None:
            db.add(EvidenceLink(evidence_file_id=original.id, target_type="coffee_warehouse",
                                target_id=str(wh.id), relation_role="warehouse_archive_source",
                                created_by=actor.id))
        linked.add(wh.id)
    db.commit()
    return {**result, "imported": counts["new"], "evidence_file_id": original.id}
