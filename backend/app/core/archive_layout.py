"""Shared category/period layout for production archive listing and R2."""

import re

GROUPS = {
    "bank": ("bank_statement", "import_bank_statement"),
    "input": ("invoice_input", "import_invoice_input"),
    "output": ("invoice_output", "import_invoice_output"),
    "purchase": ("purchase_inbound", "purchase_order_archive"),
    "sales_ledger": ("sales_ledger", "import_sales_ledger"),
    "sale": ("sales_outbound",),
    "items": ("item_archive", "consumable_archive"),
}


def archive_group(category: str) -> str:
    return next((group for group, values in GROUPS.items() if category in values), "other")


def archive_period(period: str | None) -> str:
    if period in ("INIT", "MIXED") or (period and re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", period)):
        return period
    return "UNVERIFIED"


def archive_key(category: str, period: str | None, filename: str, digest: str) -> str:
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Expected a lowercase SHA-256")
    name = archive_filename(filename)
    return f"archive/by-category/{archive_group(category)}/{archive_period(period)}/{digest}--{name}"


def archive_filename(filename: str) -> str:
    name = re.split(r"[/\\]", filename)[-1]
    name = re.sub(r'[\x00-\x1f\x7f<>:"|?*]', "_", name).strip(". ") or "file"
    stem, dot, ext = name.rpartition(".")
    if not dot or len(ext) > 12:
        stem, dot, ext = name, "", ""
    stem = stem.encode("utf-8")[:144].decode("utf-8", errors="ignore").rstrip(". ") or "file"
    return stem + dot + ext
