"""Shared category/period layout for production archive listing and R2."""

import re

GROUPS = {
    "bank": ("bank_statement", "import_bank_statement"),
    "input": ("invoice_input", "import_invoice_input"),
    "output": ("invoice_output", "import_invoice_output"),
    "purchase_finished": ("purchase_inbound", "purchase_inbound_finished", "purchase_order_archive", "erp_goods_receipt"),
    "purchase_consumable": ("purchase_inbound_consumable",),
    "sales_ledger": ("sales_ledger", "import_sales_ledger", "sales_outbound"),
    "items_finished": ("item_archive",),
    "items_consumable": ("consumable_archive",),
    "items_warehouses": ("warehouse_archive",),
}


ARCHIVE_ROOT = "原始凭证"

CATEGORY_DIR_LABELS = {
    "bank": "银行流水",
    "input": "税务发票-取得",
    "output": "税务发票-开具",
    "purchase_finished": "正品-采购入库单",
    "purchase_consumable": "耗材-采购入库单",
    "sales_ledger": "销售单明细账原件",
    "other": "其他原始凭证",
}

ITEM_CATEGORY_DIR_LABELS = {
    "item_archive": "正品档案",
    "consumable_archive": "耗材档案",
    "warehouse_archive": "仓库档案",
}

PERIOD_DIR_LABELS = {
    "INIT": "历史初始化",
    "MIXED": "跨期间",
    "UNVERIFIED": "待核验",
}

LEGACY_CN_CATEGORY_DIRS = frozenset({"销售出库单原件"})
ALLOWED_CN_CATEGORY_DIRS = frozenset(CATEGORY_DIR_LABELS.values()) | LEGACY_CN_CATEGORY_DIRS
ALLOWED_CN_ITEM_DIRS = frozenset(ITEM_CATEGORY_DIR_LABELS.values())


def archive_group(category: str) -> str:
    return next((group for group, values in GROUPS.items() if category in values), "other")


def archive_category_dir(category: str) -> str:
    if category in ITEM_CATEGORY_DIR_LABELS:
        return ITEM_CATEGORY_DIR_LABELS[category]
    return CATEGORY_DIR_LABELS.get(archive_group(category), "其他原始凭证")


def archive_period(period: str | None) -> str:
    if period in ("INIT", "MIXED") or (period and re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", period)):
        return period
    return "UNVERIFIED"


def archive_period_dir(period: str | None) -> str:
    canonical = archive_period(period)
    return PERIOD_DIR_LABELS.get(canonical, canonical)


def is_valid_cn_period_dir(period_dir: str) -> bool:
    return period_dir in PERIOD_DIR_LABELS.values() or bool(re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", period_dir))


def archive_key(
    category: str,
    period: str | None,
    filename: str,
    digest: str,
    *,
    disambiguate: bool = False,
) -> str:
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Expected a lowercase SHA-256")
    name = archive_filename(filename)
    if disambiguate:
        stem, dot, ext = name.rpartition(".")
        if not dot or len(ext) > 12:
            stem, dot, ext = name, "", ""
        stem = stem.encode("utf-8")[:134].decode("utf-8", errors="ignore")
        name = f"{stem}__{digest[:8]}{dot}{ext}"
    cat_dir = archive_category_dir(category)
    if category in ITEM_CATEGORY_DIR_LABELS:
        return f"{ARCHIVE_ROOT}/{cat_dir}/{name}"
    return f"{ARCHIVE_ROOT}/{cat_dir}/{archive_period_dir(period)}/{name}"


def archive_filename(filename: str) -> str:
    name = re.split(r"[/\\]", filename)[-1]
    name = re.sub(r'[\x00-\x1f\x7f<>:"|?*]', "_", name).strip(". ") or "file"
    stem, dot, ext = name.rpartition(".")
    if not dot or len(ext) > 12:
        stem, dot, ext = name, "", ""
    stem = stem.encode("utf-8")[:144].decode("utf-8", errors="ignore").rstrip(". ") or "file"
    return stem + dot + ext
