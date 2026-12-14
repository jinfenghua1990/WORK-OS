"""Compact presentation projection for the bank list; original rows are still in DB02."""
from app.modules.evidence.original_view import bank_source_grid

BANK_DISPLAY_KEY = "bank_display_v1"
BANK_HEADERS_KEY = "bank_display_headers_v1"


def bank_display_grid(data, filename):
    try:
        return bank_source_grid(data, filename)
    except Exception:
        return [], []


def bank_display_cells(grid, number, payload):
    headers, original = grid
    index=number-1
    if headers and 0 <= index < len(original):
        cells, parsed=original[index]
        if parsed == payload:
            return cells
    return None
