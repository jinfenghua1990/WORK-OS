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
    # Cursor pagination for pull-all (batches of 2, oldest-first)
    b1, rem1 = mod.select_target_periods(raw, months=0, max_periods=2, oldest_first_cap=True)
    assert [p["id"] for p in b1] == [1, 2] and rem1 == 2
    b2, rem2 = mod.select_target_periods(raw, months=0, after_ym="2026-10", max_periods=2, oldest_first_cap=True)
    assert [p["id"] for p in b2] == [3, 4] and rem2 == 0
    # Smart skip already-synced in pull-all mode still checks latest 2 on first batch
    smart, rem3 = mod.select_target_periods(raw, months=0, synced_yms={"2026-09", "2026-10", "2026-11", "2026-12"})
    assert [p["id"] for p in smart] == [3, 4] and rem3 == 0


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


def test_query_all_pages_continues_when_provider_caps_page_size(monkeypatch):
    def fake_query(action, query=None, body=None):
        page = query["pageIndex"]
        return {"总数": 3, "数据列表": [{"id": page}] if page <= 3 else []}

    monkeypatch.setattr(lemon_read, "_query", fake_query)
    rows, truncated = lemon_read._query_all_pages(
        "invoice-purchase-paging-list", {}, page_size=1000, max_pages=5, page_delay=0
    )
    assert [row["id"] for row in rows] == [1, 2, 3]
    assert truncated is False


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


def test_query_all_pages_stops_when_the_provider_does_not_advance(monkeypatch):
    calls = []

    def fake_query(action, query=None, body=None):
        calls.append(query["pageIndex"])
        return {"总数": 10, "数据列表": [{"id": 1}, {"id": 2}]}

    monkeypatch.setattr(lemon_read, "_query", fake_query)
    rows, truncated = lemon_read._query_all_pages(
        "invoice-purchase-paging-list", {}, page_size=2, max_pages=50, page_delay=0
    )
    # A provider that ignores pageIndex must not be paged to the ceiling.
    assert calls == [1, 2]
    assert len(rows) == 2
    assert truncated is True


def test_query_all_pages_reads_beyond_the_old_twenty_page_ceiling(monkeypatch):
    def fake_query(action, query=None, body=None):
        page = query["pageIndex"]
        return {"总数": 30, "数据列表": [{"id": page}]}

    monkeypatch.setattr(lemon_read, "_query", fake_query)
    rows, truncated = lemon_read._query_all_pages(
        "invoice-purchase-paging-list", {}, page_size=1, max_pages=40, page_delay=0
    )
    assert len(rows) == 30
    assert truncated is False


def test_repeatedly_truncated_period_is_escalated_instead_of_retried(monkeypatch):
    monkeypatch.setattr(
        mod.lemon_read,
        "read_finance",
        lambda ent: [{"id": 58, "year": 2026, "month": 12}],
    )
    monkeypatch.setattr(mod, "_truncated_attempts", lambda db, entity_id, ym, direction: 3)
    monkeypatch.setattr(mod, "write_audit_log", lambda *a, **k: None)
    called = []
    monkeypatch.setattr(
        mod.cloud_invoice_import, "preview_period",
        lambda *a, **k: called.append(a) or {"summary": {}, "items": [], "truncated": True})

    class FakeDB:
        def __init__(self):
            self.added = []
            self.commits = 0

        def add(self, row):
            self.added.append(row)

        def commit(self):
            self.commits += 1

        def rollback(self):
            pass

    db = FakeDB()
    out = mod.sync_recent_periods(
        db=db,
        storage=None,
        entity=SimpleNamespace(id=1, name="测试主体"),
        actor=SimpleNamespace(id=2, username="tester", ip_address="127.0.0.1"),
        months=1,
        directions=("input",),
        delay_seconds=0,
        dry_run=False,
        trigger="unit_test",
    )
    assert called == []
    assert out["manual_periods"] == 1
    assert out["truncated_periods"] == 0
    assert out["details"][0]["status"] == "manual_required"
    assert [row.status for row in db.added] == ["manual_required"]


def test_incremental_pagination_preserves_recheck_recent_across_batches():
    raw = [
        {"id": 1, "year": 2026, "month": 6},
        {"id": 2, "year": 2026, "month": 7},
        {"id": 3, "year": 2026, "month": 8},
        {"id": 4, "year": 2026, "month": 9},
        {"id": 5, "year": 2026, "month": 10},
        {"id": 6, "year": 2026, "month": 11},
        {"id": 7, "year": 2026, "month": 12},
    ]
    # Suppose 2026-06..2026-08 are unsynced, and 2026-09..2026-12 were synced previously.
    # With batch_size=2 and recheck_recent=2, total targets must be [06, 07, 08, 11, 12] across 3 batches.
    synced = {"2026-09", "2026-10", "2026-11", "2026-12"}
    b1, rem1 = mod.select_target_periods(
        raw, months=0, synced_yms=synced, recheck_recent=2, max_periods=2, oldest_first_cap=True
    )
    assert [p["month"] for p in b1] == [6, 7] and rem1 == 3

    b2, rem2 = mod.select_target_periods(
        raw,
        months=0,
        after_ym="2026-07",
        synced_yms=synced,
        recheck_recent=2,
        max_periods=2,
        oldest_first_cap=True,
    )
    assert [p["month"] for p in b2] == [8, 11] and rem2 == 1

    b3, rem3 = mod.select_target_periods(
        raw,
        months=0,
        after_ym="2026-11",
        synced_yms=synced,
        recheck_recent=2,
        max_periods=2,
        oldest_first_cap=True,
    )
    assert [p["month"] for p in b3] == [12] and rem3 == 0


def test_date_range_sync_filters_items_marks_partial_month_and_reuses_preview(monkeypatch):
    monkeypatch.setattr(
        mod.lemon_read,
        "read_finance",
        lambda ent: [
            {"id": 57, "year": 2026, "month": 11},
            {"id": 58, "year": 2026, "month": 12},
        ],
    )
    monkeypatch.setattr(mod, "_truncated_attempts", lambda db, entity_id, ym, direction: 0)
    monkeypatch.setattr(mod, "write_audit_log", lambda *a, **k: None)

    preview_calls = []
    confirm_calls = []

    def fake_preview(db, entity, direction, pid):
        preview_calls.append((direction, pid))
        if pid == 57:
            return {
                "summary": {"total": 2, "new": 2, "duplicate": 0, "mismatch": 0, "review": 0},
                "items": [
                    {
                        "invoice_no": "NOV-01",
                        "issue_date": "2026-11-01",
                        "classification": "new",
                        "digest": "a" * 64,
                        "_snapshot": {"no": "NOV-01"},
                    },
                    {
                        "invoice_no": "NOV-20",
                        "issue_date": "2026-11-20",
                        "classification": "new",
                        "digest": "b" * 64,
                        "_snapshot": {"no": "NOV-20"},
                    },
                ],
                "truncated": False,
            }
        return {
            "summary": {"total": 2, "new": 1, "duplicate": 1, "mismatch": 0, "review": 0},
            "items": [
                {
                    "invoice_no": "DEC-10",
                    "issue_date": "2026-12-10",
                    "classification": "duplicate",
                    "digest": "c" * 64,
                },
                {
                    "invoice_no": "DEC-25",
                    "issue_date": "2026-12-25",
                    "classification": "new",
                    "digest": "d" * 64,
                    "_snapshot": {"no": "DEC-25"},
                },
            ],
            "truncated": False,
        }

    def fake_confirm(db, storage, entity, direction, pid, chunk, actor, *, preloaded_preview=None):
        assert preloaded_preview is not None
        confirm_calls.append((pid, [x["number"] for x in chunk]))
        return {
            "imported_count": len(chunk),
            "skipped_duplicate_count": 0,
            "failed_count": 0,
        }

    monkeypatch.setattr(mod.cloud_invoice_import, "preview_period", fake_preview)
    monkeypatch.setattr(mod.cloud_invoice_import, "confirm_batch", fake_confirm)

    class FakeDB:
        def __init__(self):
            self.added = []

        def add(self, row):
            self.added.append(row)

        def commit(self):
            pass

        def rollback(self):
            pass

    db = FakeDB()
    # Full Nov (2026-11-01..30) + partial Dec (..2026-12-15):
    # - Nov imports both NOV-01 & NOV-20 and marks full "completed"
    # - Dec keeps DEC-10 (duplicate) and excludes DEC-25 (out of range), marking "range_completed"
    out = mod.sync_recent_periods(
        db=db,
        storage=None,
        entity=SimpleNamespace(id=1, name="测试主体"),
        actor=SimpleNamespace(id=2, username="tester", ip_address="127.0.0.1"),
        months=0,
        start_date="2026-11-01",
        end_date="2026-12-15",
        directions=("input",),
        delay_seconds=0,
        dry_run=False,
        trigger="manual_range",
    )
    assert preview_calls == [("input", 57), ("input", 58)]
    assert confirm_calls == [(57, ["NOV-01", "NOV-20"])]
    assert out["periods_checked"] == 2
    assert out["imported_count"] == 2
    assert out["duplicate_count"] == 1
    assert [(d["period_ym"], d["status"]) for d in out["details"]] == [
        ("2026-11", "completed"),
        ("2026-12", "range_completed"),
    ]
    assert [(row.period_ym, row.status) for row in db.added] == [
        ("2026-11", "completed"),
        ("2026-12", "range_completed"),
    ]


def test_extend_unopened_calendar_months_and_bulk_range_read(monkeypatch):
    from datetime import date, datetime

    class _FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 26, 12, 0, tzinfo=tz)

    monkeypatch.setattr(mod, "datetime", _FixedDateTime)

    # Cloud ledger periods stop at 2026-10, while today is 2026-12-26:
    # 2026-11 (202611) and 2026-12 (202612) must be appended automatically.
    extended = mod.extend_with_calendar_months_through_today(
        [{"id": 57, "year": 2026, "month": 9}, {"id": 58, "year": 2026, "month": 10}],
        today=date(2026, 12, 26),
    )
    assert [(p["id"], p["year"], p["month"], bool(p.get("virtual"))) for p in extended] == [
        (57, 2026, 9, False),
        (58, 2026, 10, False),
        (202611, 2026, 11, True),
        (202612, 2026, 12, True),
    ]

    # Virtual period ID >= 100000 in lemon_read.read_period_invoices dispatches to date-range query
    range_queries = []
    monkeypatch.setattr(
        lemon_read,
        "read_invoices_by_date_range",
        lambda ent, direction, sd, ed: (range_queries.append((direction, sd, ed)) or ([], [], False)),
    )
    lemon_read.read_period_invoices(SimpleNamespace(id=1, name="测试主体"), "input", 202611)
    assert range_queries == [("input", "2026-11-01", "2026-11-30")]

    # Bulk range read fetches contiguous months in one call without falling back to per-period preview_period
    monkeypatch.setattr(
        mod.lemon_read,
        "read_finance",
        lambda ent: [{"id": 58, "year": 2026, "month": 10}],
    )
    monkeypatch.setattr(mod, "_truncated_attempts", lambda db, entity_id, ym, direction: 0)
    monkeypatch.setattr(mod, "write_audit_log", lambda *a, **k: None)

    bulk_calls = []
    per_period_calls = []
    progress_msgs = []

    def fake_bulk(db, entity, direction, span):
        bulk_calls.append((direction, [mod._period_ym(p) for p in span]))
        return {
            mod._period_ym(p): {
                "summary": {"total": 1, "new": 1, "duplicate": 0, "mismatch": 0, "review": 0},
                "items": [
                    {
                        "invoice_no": f"INV-{mod._period_ym(p)}",
                        "issue_date": f"{mod._period_ym(p)}-05",
                        "classification": "new",
                        "digest": "e" * 64,
                        "_snapshot": {"no": f"INV-{mod._period_ym(p)}"},
                    }
                ],
                "truncated": False,
            }
            for p in span
        }

    monkeypatch.setattr(mod.cloud_invoice_import, "preview_periods_bulk", fake_bulk)
    monkeypatch.setattr(
        mod.cloud_invoice_import,
        "preview_period",
        lambda *a, **k: per_period_calls.append(a) or {"summary": {}, "items": [], "truncated": False},
    )
    monkeypatch.setattr(
        mod.cloud_invoice_import,
        "confirm_batch",
        lambda db, storage, entity, direction, pid, chunk, actor, *, preloaded_preview=None: {
            "imported_count": len(chunk),
            "skipped_duplicate_count": 0,
            "failed_count": 0,
        },
    )

    class FakeDB:
        def __init__(self):
            self.added = []

        def execute(self, stmt):
            class _Res:
                def all(self):
                    return [("2026-10", "input")]

            return _Res()

        def add(self, row):
            self.added.append(row)

        def commit(self):
            pass

        def rollback(self):
            pass

    out = mod.sync_recent_periods(
        db=FakeDB(),
        storage=None,
        entity=SimpleNamespace(id=1, name="测试主体"),
        actor=SimpleNamespace(id=2, username="tester", ip_address="127.0.0.1"),
        months=0,
        skip_synced=True,
        recheck_recent=2,
        directions=("input",),
        delay_seconds=0,
        dry_run=False,
        trigger="scheduled_cli",
        include_unopened_months=True,
        use_bulk_range_read=True,
        progress_callback=progress_msgs.append,
    )
    # 2026-10 was already completed, while 2026-11 and 2026-12 are unopened/unsynced + latest 2 months!
    assert bulk_calls == [("input", ["2026-11", "2026-12"])]
    assert per_period_calls == []
    assert out["imported_count"] == 2
    assert len(progress_msgs) >= 2


def test_empty_local_invoices_forces_full_baseline_even_with_stale_sync_marks(monkeypatch):
    monkeypatch.setattr(
        mod.lemon_read,
        "read_finance",
        lambda ent: [
            {"id": 55, "year": 2026, "month": 7},
            {"id": 56, "year": 2026, "month": 8},
            {"id": 57, "year": 2026, "month": 9},
            {"id": 58, "year": 2026, "month": 10},
        ],
    )
    monkeypatch.setattr(mod, "_truncated_attempts", lambda db, entity_id, ym, direction: 0)
    monkeypatch.setattr(mod, "write_audit_log", lambda *a, **k: None)

    bulk_calls = []

    def fake_bulk(db, entity, direction, span):
        bulk_calls.append((direction, [mod._period_ym(p) for p in span]))
        return {
            mod._period_ym(p): {
                "summary": {"total": 0, "new": 0, "duplicate": 0, "mismatch": 0, "review": 0},
                "items": [],
                "truncated": False,
            }
            for p in span
        }

    monkeypatch.setattr(mod.cloud_invoice_import, "preview_periods_bulk", fake_bulk)

    class FakeResetDB:
        def execute(self, stmt):
            class _Res:
                def all(self):
                    # Stale completed marks exist for 2026-07..2026-10
                    return [("2026-07", "input"), ("2026-08", "input"), ("2026-09", "input"), ("2026-10", "input")]

            return _Res()

        def scalar(self, stmt):
            # 0 local ningmengyun_acc invoices exist (e.g. after data reset or incomplete first run)
            return 0

        def add(self, row):
            pass

        def commit(self):
            pass

        def rollback(self):
            pass

    mod.sync_recent_periods(
        db=FakeResetDB(),
        storage=None,
        entity=SimpleNamespace(id=1, name="测试主体"),
        actor=SimpleNamespace(id=2, username="tester", ip_address="127.0.0.1"),
        months=0,
        skip_synced=True,
        recheck_recent=2,
        directions=("input",),
        delay_seconds=0,
        dry_run=False,
        trigger="scheduled_cli",
        include_unopened_months=False,
        use_bulk_range_read=True,
    )
    # Despite stale 'completed' marks, all 4 periods are re-scanned because local invoice count is 0!
    assert bulk_calls == [("input", ["2026-07", "2026-08", "2026-09", "2026-10"])]


def test_late_entry_lookback_uncredited_count_and_attention_snapshot(monkeypatch):
    monkeypatch.setattr(
        mod.lemon_read,
        "read_finance",
        lambda ent: [
            {"id": 57, "year": 2026, "month": 9},
            {"id": 58, "year": 2026, "month": 10},
            {"id": 59, "year": 2026, "month": 11},
            {"id": 60, "year": 2026, "month": 12},
        ],
    )
    # Recently entered headers reveal a late-collected 2026-10 invoice!
    monkeypatch.setattr(
        mod.lemon_read,
        "read_recently_entered_invoice_headers",
        lambda ent, d, es, ee, **kw: (
            [
                {"发票号码": "LATE-OCT-1", "开票日期": "2026-10-17", "录入日期": "2026-12-20"},
                {"发票号码": "DEC-1", "开票日期": "2026-12-18", "录入日期": "2026-12-20"},
            ],
            False,
        ),
    )
    monkeypatch.setattr(
        mod.lemon_read,
        "count_uncredited_purchase_invoices",
        lambda ent, sd, ed: 3,
    )
    monkeypatch.setattr(mod, "_truncated_attempts", lambda db, entity_id, ym, direction: 0)

    audit_snapshots = []
    monkeypatch.setattr(
        mod,
        "write_audit_log",
        lambda db, **kwargs: audit_snapshots.append(kwargs.get("after_snapshot")),
    )

    scanned_yms = []

    def fake_bulk(db, entity, direction, span):
        yms = [mod._period_ym(p) for p in span]
        scanned_yms.extend(yms)
        return {
            ym: {
                "summary": {"total": 1, "new": 0, "duplicate": 0, "mismatch": 0, "review": 1 if ym == "2026-10" else 0},
                "items": (
                    [
                        {
                            "invoice_no": "REV-OCT-1",
                            "issue_date": "2026-10-17",
                            "counterparty_name": "测试供应商",
                            "cloud_total": "100.00",
                            "cloud_status": "已红冲",
                            "classification": "review",
                            "reason": "仅支持状态正常的蓝字/红字发票，红冲或作废需人工处理",
                            "existing_id": None,
                            "digest": None,
                        }
                    ]
                    if ym == "2026-10"
                    else []
                ),
                "truncated": False,
                "latest_issue_date": f"{ym}-18",
                "latest_entry_date": "2026-12-20",
            }
            for ym in yms
        }

    monkeypatch.setattr(mod.cloud_invoice_import, "preview_periods_bulk", fake_bulk)

    class FakeDB:
        def execute(self, stmt):
            class _Res:
                def all(self):
                    return [
                        ("2026-09", "input"),
                        ("2026-10", "input"),
                        ("2026-11", "input"),
                        ("2026-12", "input"),
                    ]

            return _Res()

        def scalar(self, stmt):
            return 100  # non-zero local count so baseline reset does NOT trigger

        def add(self, row):
            pass

        def commit(self):
            pass

        def rollback(self):
            pass

    out = mod.sync_recent_periods(
        db=FakeDB(),
        storage=None,
        entity=SimpleNamespace(id=1, name="测试主体"),
        actor=SimpleNamespace(id=2, username="tester", ip_address="127.0.0.1"),
        months=0,
        skip_synced=True,
        recheck_recent=2,
        directions=("input",),
        delay_seconds=0,
        dry_run=False,
        trigger="scheduled_cli",
        include_unopened_months=False,
        use_bulk_range_read=True,
        entry_lookback_days=30,
        check_uncredited=True,
    )
    # 2026-10 was previously completed & outside recheck_recent=2, yet got pulled back by entry lookback!
    assert out["late_entry_backfill_yms"] == ["2026-10"]
    assert scanned_yms == ["2026-10", "2026-11", "2026-12"]
    assert out["uncredited_input_count"] == 3
    assert out["latest_cloud_entry_date"] == "2026-12-20"
    assert out["latest_cloud_issue_date"] == "2026-12-18"
    assert out["attention_total"] == 1
    assert out["attention_truncated"] is False
    assert out["attention_items"][0]["invoice_no"] == "REV-OCT-1"
    assert len(audit_snapshots) == 1
    assert audit_snapshots[0]["uncredited_input_count"] == 3
    assert audit_snapshots[0]["late_entry_backfill_yms"] == ["2026-10"]
    assert len(audit_snapshots[0]["attention_items"]) == 1


def test_router_recent_sync_payload_defaults_and_explicit_force_all(monkeypatch):
    from app.modules.tax_integration import router as tax_router

    captured = []

    def fake_sync(db, storage, entity, actor, **kwargs):
        captured.append(kwargs)
        return {"ok": True}

    monkeypatch.setattr(tax_router.daily_invoice_sync, "sync_recent_periods", fake_sync)
    entity = SimpleNamespace(id=1, name="测试主体")
    actor = SimpleNamespace(id=2, username="tester", ip_address="127.0.0.1")

    default_req = tax_router.CloudInvoiceRecentSyncRequest(entity_id=1, confirmed=True)
    assert default_req.mode == "incremental"
    assert default_req.force_all is False
    assert tax_router._describe_sync_job(default_req) == "柠檬云进销项 · 增量补齐+复查近2期"
    tax_router.run_recent_sync_from_payload(None, None, entity, actor, default_req, batch_paginated=False)

    smart_all_req = tax_router.CloudInvoiceRecentSyncRequest(entity_id=1, mode="all", confirmed=True)
    assert smart_all_req.force_all is False
    assert tax_router._describe_sync_job(smart_all_req) == "柠檬云进销项 · 全部期间智能补漏"
    tax_router.run_recent_sync_from_payload(None, None, entity, actor, smart_all_req, batch_paginated=False)

    explicit_force_req = tax_router.CloudInvoiceRecentSyncRequest(
        entity_id=1, mode="all", force_all=True, direction="input", confirmed=True
    )
    assert tax_router._describe_sync_job(explicit_force_req) == "柠檬云进项 · 一键全部拉取"
    tax_router.run_recent_sync_from_payload(None, None, entity, actor, explicit_force_req, batch_paginated=False)

    assert len(captured) == 3
    # 1. Default incremental: skips completed history, rechecks recent 2 months, scans 30-day late entries.
    assert captured[0]["skip_synced"] is True
    assert captured[0]["recheck_recent"] == 2
    assert captured[0]["entry_lookback_days"] == 30
    assert captured[0]["trigger"] == "manual_incremental"
    assert captured[0]["directions"] == ("input", "output")
    # 2. All mode without force_all: smart backfill skipping completed history.
    assert captured[1]["skip_synced"] is True
    assert captured[1]["recheck_recent"] == 2
    assert captured[1]["entry_lookback_days"] == 30
    assert captured[1]["trigger"] == "manual_all"
    # 3. All mode with explicit force_all=True: full rescan of every historical period.
    assert captured[2]["skip_synced"] is False
    assert captured[2]["recheck_recent"] == 2
    assert captured[2]["entry_lookback_days"] == 0
    assert captured[2]["trigger"] == "manual_all"
    assert captured[2]["directions"] == ("input",)


def test_review_or_mismatch_period_marked_needs_review_and_rechecked_incrementally(monkeypatch):
    monkeypatch.setattr(
        mod.lemon_read,
        "read_finance",
        lambda ent: [
            {"id": 57, "year": 2026, "month": 9},
            {"id": 58, "year": 2026, "month": 10},
            {"id": 59, "year": 2026, "month": 11},
            {"id": 60, "year": 2026, "month": 12},
        ],
    )
    monkeypatch.setattr(mod, "_truncated_attempts", lambda db, entity_id, ym, direction: 0)
    monkeypatch.setattr(mod, "write_audit_log", lambda *a, **k: None)

    phase = {"resolved": False}
    scanned_runs = []

    def fake_bulk(db, entity, direction, span):
        yms = [mod._period_ym(p) for p in span]
        scanned_runs.append(yms)
        out = {}
        for ym in yms:
            has_review = ym == "2026-09" and not phase["resolved"]
            out[ym] = {
                "summary": {
                    "total": 1 if has_review else 0,
                    "new": 0,
                    "duplicate": 0,
                    "mismatch": 0,
                    "review": 1 if has_review else 0,
                },
                "items": (
                    [
                        {
                            "invoice_no": "REV-SEP-1",
                            "issue_date": "2026-09-12",
                            "counterparty_name": "测试供应商",
                            "cloud_total": "100.00",
                            "cloud_status": "作废",
                            "classification": "review",
                            "reason": "作废需人工核对",
                            "existing_id": None,
                            "digest": None,
                        }
                    ]
                    if has_review
                    else []
                ),
                "truncated": False,
            }
        return out

    monkeypatch.setattr(mod.cloud_invoice_import, "preview_periods_bulk", fake_bulk)

    class StatefulJobDB:
        def __init__(self):
            # 2026-09 was previously completed, then got a newer needs_review on run 1;
            # 2026-10..12 are completed.
            self.rows = [
                ("2026-09", "input", "completed"),
                ("2026-09", "input", "needs_review"),
                ("2026-10", "input", "completed"),
                ("2026-11", "input", "completed"),
                ("2026-12", "input", "completed"),
            ]

        def execute(self, stmt):
            rows = list(self.rows)

            class _Res:
                def all(self):
                    return rows

            return _Res()

        def scalar(self, stmt):
            return 50

        def add(self, row):
            self.rows.append((row.period_ym, row.direction, row.status))

        def commit(self):
            pass

        def rollback(self):
            pass

    db = StatefulJobDB()
    ent = SimpleNamespace(id=1, name="测试主体")
    actor = SimpleNamespace(id=2, username="tester", ip_address="127.0.0.1")

    # Run 1: 2026-09 is >2 months old, yet its latest status is needs_review -> must still be rechecked!
    res1 = mod.sync_recent_periods(
        db=db,
        storage=None,
        entity=ent,
        actor=actor,
        months=0,
        skip_synced=True,
        recheck_recent=2,
        directions=("input",),
        delay_seconds=0,
        dry_run=False,
        trigger="scheduled_cli",
        include_unopened_months=False,
        use_bulk_range_read=True,
        entry_lookback_days=0,
    )
    assert scanned_runs == [["2026-09"], ["2026-11", "2026-12"]]
    assert res1["needs_review_periods"] == 1
    assert any(d["period_ym"] == "2026-09" and d["status"] == "needs_review" for d in res1["details"])
    assert db.rows[-3] == ("2026-09", "input", "needs_review")

    # Run 2: once 2026-09 review is resolved, it is rechecked one more time and promoted to completed.
    scanned_runs.clear()
    phase["resolved"] = True
    res2 = mod.sync_recent_periods(
        db=db,
        storage=None,
        entity=ent,
        actor=actor,
        months=0,
        skip_synced=True,
        recheck_recent=2,
        directions=("input",),
        delay_seconds=0,
        dry_run=False,
        trigger="scheduled_cli",
        include_unopened_months=False,
        use_bulk_range_read=True,
        entry_lookback_days=0,
    )
    assert scanned_runs == [["2026-09"], ["2026-11", "2026-12"]]
    assert res2["needs_review_periods"] == 0
    assert any(d["period_ym"] == "2026-09" and d["status"] == "completed" for d in res2["details"])

    # Run 3: now 2026-09's latest status is completed, so incremental skips it cleanly.
    scanned_runs.clear()
    mod.sync_recent_periods(
        db=db,
        storage=None,
        entity=ent,
        actor=actor,
        months=0,
        skip_synced=True,
        recheck_recent=2,
        directions=("input",),
        delay_seconds=0,
        dry_run=False,
        trigger="scheduled_cli",
        include_unopened_months=False,
        use_bulk_range_read=True,
        entry_lookback_days=0,
    )
    assert scanned_runs == [["2026-11", "2026-12"]]


def test_late_entry_lookback_truncation_is_preserved_in_summary_and_audit(monkeypatch):
    monkeypatch.setattr(
        mod.lemon_read,
        "read_finance",
        lambda ent: [{"id": 60, "year": 2026, "month": 12}],
    )
    monkeypatch.setattr(
        mod.lemon_read,
        "read_recently_entered_invoice_headers",
        lambda ent, d, es, ee, **kw: (
            [{"发票号码": "DEC-1", "开票日期": "2026-12-18", "录入日期": "2026-12-20"}],
            d == "input",
        ),
    )
    monkeypatch.setattr(mod, "_truncated_attempts", lambda db, entity_id, ym, direction: 0)
    monkeypatch.setattr(
        mod.cloud_invoice_import,
        "preview_periods_bulk",
        lambda db, entity, direction, span: {
            mod._period_ym(p): {
                "summary": {"total": 0, "new": 0, "duplicate": 0, "mismatch": 0, "review": 0},
                "items": [],
                "truncated": False,
            }
            for p in span
        },
    )
    audit_snapshots = []
    monkeypatch.setattr(
        mod,
        "write_audit_log",
        lambda db, **kwargs: audit_snapshots.append(kwargs.get("after_snapshot")),
    )

    class FakeDB:
        def execute(self, stmt):
            class _Res:
                def all(self):
                    return []

            return _Res()

        def add(self, row):
            pass

        def commit(self):
            pass

        def rollback(self):
            pass

    out = mod.sync_recent_periods(
        db=FakeDB(),
        storage=None,
        entity=SimpleNamespace(id=1, name="测试主体"),
        actor=SimpleNamespace(id=2, username="tester", ip_address="127.0.0.1"),
        months=0,
        skip_synced=True,
        recheck_recent=2,
        directions=("input", "output"),
        delay_seconds=0,
        dry_run=False,
        trigger="scheduled_cli",
        include_unopened_months=False,
        use_bulk_range_read=True,
        entry_lookback_days=30,
    )
    assert out["late_entry_truncated"] is True
    assert out["late_entry_truncated_directions"] == ["input"]
    assert len(audit_snapshots) == 1
    assert audit_snapshots[0]["late_entry_truncated"] is True
    assert audit_snapshots[0]["late_entry_truncated_directions"] == ["input"]
