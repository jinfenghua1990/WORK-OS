from types import SimpleNamespace

from app.core.errors import AppError
from app.modules.tax_integration import daily_invoice_sync as mod
from app.modules.tax_integration import lemon_read


def test_select_target_periods_orders_and_slices():
    raw = [
        {"id": 4, "year": 2026, "month": 12},
        {"id": 1, "year": 2026, "month": 9},
        {"id": 3, "year": 2026, "month": 11},
        {"id": 2, "year": 2026, "month": 10},
    ]
    latest, rem = mod.select_target_periods(raw, months=2)
    assert [p["id"] for p in latest] == [3, 4] and rem == 0
    all_p, rem = mod.select_target_periods(raw, months=0)
    assert [p["id"] for p in all_p] == [1, 2, 3, 4] and rem == 0
    # Until mode skips already-synced older periods while always re-checking latest 2 <= end_ym
    until_p, rem = mod.select_target_periods(raw, end_ym="2026-11", synced_yms={"2026-09", "2026-10"})
    assert [p["id"] for p in until_p] == [2, 3] and rem == 0
    # Explicit start_ym..end_ym range
    range_p, rem = mod.select_target_periods(raw, start_ym="2026-09", end_ym="2026-10")
    assert [p["id"] for p in range_p] == [1, 2] and rem == 0


def test_query_all_pages_paginates_without_truncation(monkeypatch):
    calls = []

    def fake_query(action, query=None, body=None):
        calls.append((action, query["pageIndex"]))
        if query["pageIndex"] == 1:
            return {"总数": 3, "数据列表": [{"id": 1}, {"id": 2}]}
        return {"总数": 3, "数据列表": [{"id": 3}]}

    monkeypatch.setattr(lemon_read, "_query", fake_query)
    rows, truncated = lemon_read._query_all_pages(
        "invoice-purchase-paging-list", {}, page_size=2, max_pages=5, page_delay=0
    )
    assert [r["id"] for r in rows] == [1, 2, 3]
    assert truncated is False
    assert calls == [("invoice-purchase-paging-list", 1), ("invoice-purchase-paging-list", 2)]


def test_sync_recent_periods_dry_run_and_backoff(monkeypatch):
    monkeypatch.setattr(
        mod.lemon_read,
        "read_finance",
        lambda ent: [{"id": 57, "year": 2026, "month": 11}, {"id": 58, "year": 2026, "month": 12}],
    )
    attempts = {"n": 0}

    def fake_preview(db, entity, direction, pid):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise AppError("LEMON_UNAVAILABLE", "transient", status_code=503)
        return {
            "summary": {"total": 2, "new": 1, "duplicate": 0, "mismatch": 1, "review": 0},
            "items": [
                {"invoice_no": f"INV-{pid}-{direction}", "classification": "new", "digest": "a" * 64},
                {"invoice_no": f"MIS-{pid}-{direction}", "classification": "mismatch", "digest": None},
            ],
            "truncated": False,
        }

    monkeypatch.setattr(mod.cloud_invoice_import, "preview_period", fake_preview)
    ent = SimpleNamespace(id=1, name="测试主体")
    actor = SimpleNamespace(id=2, username="tester", ip_address="127.0.0.1")
    out = mod.sync_recent_periods(
        db=None,
        storage=None,
        entity=ent,
        actor=actor,
        months=1,
        directions=("input", "output"),
        delay_seconds=0,
        dry_run=True,
        trigger="unit_test",
    )
    assert out["periods_checked"] == 1
    assert out["imported_count"] == 2
    assert out["mismatch_count"] == 2
    assert out["failed_count"] == 0
    assert attempts["n"] == 3
