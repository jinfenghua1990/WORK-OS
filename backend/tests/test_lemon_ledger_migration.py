"""Unit tests for LemonCloud formal ledger migration helpers and reconciliation."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.core.errors import AppError
from app.modules.foundation.deps import CurrentUser
from app.modules.ledger import service as ledger_service
from app.modules.tax_integration import historical_backfill, lemon_ledger_migration


def _actor() -> CurrentUser:
    return CurrentUser(
        id=1,
        username="jinfenghua",
        display_name="金锋华",
        email="owner@example.com",
        roles=frozenset({"owner"}),
        ip_address=None,
    )


def test_validate_before_period_relaxed_and_bounded():
    ref = date(2026, 12, 21)
    assert historical_backfill.next_period_ym("2026-09") == "2026-10"
    assert historical_backfill.next_period_ym("2026-12") == "2027-01"
    assert historical_backfill._validate_before_period("2026-10", today=ref) == "2026-10"
    assert historical_backfill._validate_before_period("2027-01", today=ref) == "2027-01"
    assert historical_backfill._validate_before_period(None, today=ref) == "2026-06"

    with pytest.raises(AppError) as bad_fmt:
        historical_backfill._validate_before_period("2026-13", today=ref)
    assert bad_fmt.value.status_code == 422

    with pytest.raises(AppError) as too_future:
        historical_backfill._validate_before_period("2027-02", today=ref)
    assert too_future.value.status_code == 422


def test_post_lemon_migration_posts_only_lemon_drafts_and_preserves_direct_dual_approval(monkeypatch):
    actor = _actor()
    e1 = SimpleNamespace(
        id=101,
        entity_id=1,
        entry_no="LM-202606-513",
        entry_date=date(2026, 6, 30),
        period_ym="2026-06",
        status="draft",
        total_base_debit=Decimal("100.00"),
        total_base_credit=Decimal("100.00"),
    )
    e2 = SimpleNamespace(
        id=102,
        entity_id=1,
        entry_no="LM-202609-572",
        entry_date=date(2026, 9, 30),
        period_ym="2026-09",
        status="draft",
        total_base_debit=Decimal("250.50"),
        total_base_credit=Decimal("250.50"),
    )

    db = MagicMock()
    db.scalar.return_value = None  # no archive cutover
    db.scalars.return_value.all.return_value = [e1, e2]
    db.execute.side_effect = [
        MagicMock(),  # advisory lock
        MagicMock(fetchall=lambda: [("2026-09",)]),  # existing accounting_periods
    ]

    posted_ids: list[int] = []

    def fake_post_internal(_db, entry, _actor):
        posted_ids.append(entry.id)
        entry.status = "posted"
        return entry

    audits: list[dict] = []

    def fake_audit(_db, **kwargs):
        audits.append(kwargs)

    monkeypatch.setattr(ledger_service, "_post_journal_entry_internal", fake_post_internal)
    monkeypatch.setattr(historical_backfill, "write_audit_log", fake_audit)

    res = historical_backfill.post_lemon_migration(db, 1, "2026-09", actor, note="测试授权")
    assert posted_ids == [101, 102]
    assert res["posted_count"] == 2
    assert res["total_base_debit"] == "350.50"
    assert res["total_base_credit"] == "350.50"
    assert res["periods"] == ["2026-06", "2026-09"]
    assert res["created_periods"] == ["2026-06"]
    db.add.assert_called_once()
    db.flush.assert_called_once()
    db.commit.assert_called_once()
    assert len(audits) == 1
    assert audits[0]["action"] == "ledger.lemon_migration_post"
    assert audits[0]["after_snapshot"]["note"] == "测试授权"

    # Verify direct posting dual-approval safeguard is completely untouched.
    manual_entry = SimpleNamespace(id=999, entry_type="manual", source_type="lemon_backfill:tax_filing")
    db_direct = MagicMock()
    db_direct.execute.return_value.scalar_one_or_none.return_value = manual_entry
    with pytest.raises(AppError) as direct_err:
        ledger_service.post_journal_entry_direct(db_direct, 999, actor)
    assert direct_err.value.code == "DUAL_APPROVAL_REQUIRED"


def test_remove_rule_bookkeep_drafts_unlinks_invoices_and_rejects_posted_or_unexpected_fk(monkeypatch):
    actor = _actor()

    # Case 1: rejects posted rule_bookkeep journal
    db_posted = MagicMock()
    db_posted.scalar.return_value = None  # no archive cutover
    monkeypatch.setattr(
        historical_backfill,
        "inspect_rule_bookkeep_drafts",
        lambda _db, _eid, _tp: {
            "total": 1,
            "by_status": {"posted": 1},
            "draft_ids": [],
            "draft_entry_nos": [],
            "non_draft_entries": [{"id": 10, "entry_no": "RB-1", "period_ym": "2026-07", "status": "posted"}],
            "fk_counts": {},
        },
    )
    with pytest.raises(AppError) as err_posted:
        historical_backfill.remove_rule_bookkeep_drafts(db_posted, 1, "2026-09", actor)
    assert err_posted.value.code == "RULE_BOOKKEEP_NOT_DRAFT"

    # Case 2: rejects unexpected non-invoice/bank FK reference
    db_fk = MagicMock()
    db_fk.scalar.return_value = None  # no archive cutover
    monkeypatch.setattr(
        historical_backfill,
        "inspect_rule_bookkeep_drafts",
        lambda _db, _eid, _tp: {
            "total": 1,
            "by_status": {"draft": 1},
            "draft_ids": [20],
            "draft_entry_nos": ["RB-2"],
            "non_draft_entries": [],
            "fk_counts": {"invoices.journal_entry_id": 1, "subledger_items.journal_entry_id": 2},
        },
    )
    with pytest.raises(AppError) as err_fk:
        historical_backfill.remove_rule_bookkeep_drafts(db_fk, 1, "2026-09", actor)
    assert err_fk.value.code == "RULE_BOOKKEEP_UNEXPECTED_FK"

    # Case 3: succeeds when invoices.journal_entry_id and bank_transactions.journal_entry_id reference drafts
    db_ok = MagicMock()
    db_ok.scalar.return_value = None  # no archive cutover
    monkeypatch.setattr(
        historical_backfill,
        "inspect_rule_bookkeep_drafts",
        lambda _db, _eid, _tp: {
            "total": 2,
            "by_status": {"draft": 2},
            "draft_ids": [31, 32],
            "draft_entry_nos": ["RB-202607-1", "RB-202608-1"],
            "non_draft_entries": [],
            "fk_counts": {"invoices.journal_entry_id": 2, "bank_transactions.journal_entry_id": 1},
        },
    )
    exec_results = [
        MagicMock(),  # advisory lock
        MagicMock(fetchall=lambda: [(501,), (502,)]),  # UPDATE invoices RETURNING id
        MagicMock(fetchall=lambda: [(701,)]),  # UPDATE bank_transactions RETURNING id
        MagicMock(
            mappings=lambda: MagicMock(
                all=lambda: [
                    {"id": 31, "entry_no": "RB-202607-1"},
                    {"id": 32, "entry_no": "RB-202608-1"},
                ]
            )
        ),  # DELETE journal_entries RETURNING id, entry_no
    ]
    db_ok.execute.side_effect = exec_results
    audits: list[dict] = []
    monkeypatch.setattr(historical_backfill, "write_audit_log", lambda _db, **kw: audits.append(kw))

    res = historical_backfill.remove_rule_bookkeep_drafts(db_ok, 1, "2026-09", actor)
    assert res["deleted_journals"] == 2
    assert res["unlinked_invoices"] == 2
    assert res["unlinked_invoice_ids"] == [501, 502]
    assert res["unlinked_bank_transactions"] == 1
    assert res["unlinked_bank_tx_ids"] == [701]
    db_ok.commit.assert_called_once()
    assert audits[0]["action"] == "ledger.rule_draft_superseded"
    assert audits[0]["before_snapshot"]["unlinked_bank_tx_ids"] == [701]


def test_link_invoices_to_lemon_journals_links_only_A_and_B(monkeypatch):
    actor = _actor()
    db = MagicMock()
    db.get.return_value = SimpleNamespace(id=1, name="浙江柴本网络科技有限公司")

    snapshot = {
        "entity_id": 1,
        "account": "浙江柴本网络科技有限公司",
        "invoices": [
            # Category A: exact single voucher
            {
                "local_id": 10,
                "number": "INV-A",
                "direction": "input",
                "total": 100.00,
                "cloud_voucher_id": "6",
                "line_comparison": {"cloud_only": [], "local_only": []},
                "subjects": [{"subject_code": "1405", "debit": "88.50", "credit": "0"}],
                "voucher_context": [{"period": "2026-06", "number": "记-1"}],
                "group_match": None,
            },
            # Category B: exact non-inferred group match
            {
                "local_id": 11,
                "number": "INV-B",
                "direction": "input",
                "total": 50.00,
                "cloud_voucher_id": "",
                "line_comparison": {"cloud_only": [], "local_only": []},
                "subjects": [],
                "voucher_context": [],
                "group_match": {"period": "2026-07", "voucher_no": "记-2", "voucher_id": 502, "status": "汇总金额与税额一致"},
            },
            # Inferred group match -> MUST skip
            {
                "local_id": 12,
                "number": "INV-INF",
                "direction": "input",
                "total": 30.00,
                "cloud_voucher_id": "",
                "line_comparison": {"cloud_only": [], "local_only": []},
                "subjects": [],
                "voucher_context": [],
                "group_match": {"period": "2026-07", "voucher_no": "记-2", "voucher_id": 502, "status": "推断匹配"},
            },
            # Already linked -> MUST skip
            {
                "local_id": 13,
                "number": "INV-ALREADY",
                "direction": "input",
                "total": 100.00,
                "cloud_voucher_id": "6",
                "line_comparison": {"cloud_only": [], "local_only": []},
                "subjects": [{"subject_code": "1405"}],
                "voucher_context": [{"period": "2026-06", "number": "记-1"}],
                "group_match": None,
            },
        ],
        "bank_transactions": [
            {"id": 1, "status": "候选待复核", "references": [{"voucher_no": "记-1"}]},
            {"id": 2, "status": "无候选", "references": []},
        ],
    }
    monkeypatch.setattr(
        "app.modules.ledger.historical_subject_snapshot.read_subject_snapshot",
        lambda _eid, _name, db=None: snapshot,
    )

    hv_rows = [
        {"hv_id": 501, "period_ym": "2026-06", "voucher_no": "记-1", "cloud_vid": "6", "je_id": 901, "entry_no": "LM-202606-501", "je_status": "posted"},
        {"hv_id": 502, "period_ym": "2026-07", "voucher_no": "记-2", "cloud_vid": "9", "je_id": 902, "entry_no": "LM-202607-502", "je_status": "posted"},
    ]
    inv_rows = [
        {"id": 10, "entity_id": 1, "invoice_no": "INV-A", "direction": "input", "issue_date": "2026-06-05", "total_amount": Decimal("100.00"), "tax_status": "normal", "journal_entry_id": None},
        {"id": 11, "entity_id": 1, "invoice_no": "INV-B", "direction": "input", "issue_date": "2026-07-05", "total_amount": Decimal("50.00"), "tax_status": "normal", "journal_entry_id": None},
        {"id": 12, "entity_id": 1, "invoice_no": "INV-INF", "direction": "input", "issue_date": "2026-07-06", "total_amount": Decimal("30.00"), "tax_status": "normal", "journal_entry_id": None},
        {"id": 13, "entity_id": 1, "invoice_no": "INV-ALREADY", "direction": "input", "issue_date": "2026-06-05", "total_amount": Decimal("100.00"), "tax_status": "normal", "journal_entry_id": 888},
    ]

    db.execute.side_effect = [
        MagicMock(mappings=lambda: MagicMock(all=lambda: hv_rows)),
        MagicMock(mappings=lambda: MagicMock(all=lambda: inv_rows)),
        MagicMock(rowcount=1),  # UPDATE invoice 10
        MagicMock(rowcount=1),  # UPDATE invoice 11
    ]
    audits: list[dict] = []
    monkeypatch.setattr(historical_backfill, "write_audit_log", lambda _db, **kw: audits.append(kw))

    res = historical_backfill.link_invoices_to_lemon_journals(db, 1, "2026-09", actor, dry_run=False)
    assert res["linked_total"] == 2
    assert res["linked_A"] == 1
    assert res["linked_B"] == 1
    assert res["already_linked"] == 1
    assert res["unmatched_or_not_AB"] == 1
    assert res["bank_linked"] == 0
    assert res["bank_candidate_skipped"] == 1
    assert res["bank_unmatched"] == 1
    assert len(audits) == 2
    assert all(a["action"] == "treasury.voucher_link" for a in audits)


def test_lock_migrated_periods_blocks_when_drafts_remain_and_locks_when_clean(monkeypatch):
    actor = _actor()
    db_dirty = MagicMock()
    db_dirty.execute.side_effect = [MagicMock(), MagicMock(scalar=lambda: 3)]
    with pytest.raises(AppError) as err:
        historical_backfill.lock_migrated_periods(db_dirty, 1, "2026-09", actor)
    assert err.value.code == "PERIOD_LOCK_DRAFT_REMAINING"

    db_clean = MagicMock()
    db_clean.execute.side_effect = [
        MagicMock(),  # lock
        MagicMock(scalar=lambda: 0),  # remaining drafts
        MagicMock(fetchall=lambda: [("2026-09",), ("2026-08",)]),  # updated periods
    ]
    audits: list[dict] = []
    monkeypatch.setattr(historical_backfill, "write_audit_log", lambda _db, **kw: audits.append(kw))
    res = historical_backfill.lock_migrated_periods(db_clean, 1, "2026-09", actor)
    assert res["locked_count"] == 2
    assert res["locked_periods"] == ["2026-08", "2026-09"]
    db_clean.commit.assert_called_once()
    assert audits[0]["action"] == "period.migration_lock"


def test_reconcile_trial_balances_parent_prefix_and_red_flip_explanation():
    lemon_rows = [
        {
            "科目编码": "1002",
            "科目名称": "银行存款",
            "本期发生-借方": "900.00",
            "本期发生-贷方": "200.00",
            "期末余额-借方": "700.00",
            "期末余额-贷方": "0.00",
        },
        {
            "科目编码": "1002001",
            "科目名称": "农商行",
            "本期发生-借方": "900.00",
            "本期发生-贷方": "200.00",
            "期末余额-借方": "700.00",
            "期末余额-贷方": "0.00",
        },
    ]
    # Suppose a -100 red debit line was flipped to +100 credit in WORK-OS:
    # Lemon: dr=900 (1000 - 100), cr=200 -> net 700
    # WORK-OS: dr=1000, cr=300 (200 + 100) -> net 700, dr_diff=+100, cr_diff=+100, red_flip=+100
    cum = {"1002001": (Decimal("1000.00"), Decimal("300.00"))}
    per = {"1002001": (Decimal("1000.00"), Decimal("300.00"))}
    flips = {"1002001": Decimal("100.00")}

    res = lemon_ledger_migration.reconcile_trial_balances_for_rows("2026-06", lemon_rows, cum, per, flips)
    assert res["ending_diffs"] == []
    assert res["movement_diffs_explained_count"] == 2
    assert res["movement_diffs_unexplained"] == []

    # Introduce a 0.01 ending balance error -> must be flagged
    bad_cum = {"1002001": (Decimal("1000.01"), Decimal("300.00"))}
    bad_res = lemon_ledger_migration.reconcile_trial_balances_for_rows("2026-06", lemon_rows, bad_cum, per, flips)
    assert len(bad_res["ending_diffs"]) == 2
    assert bad_res["ending_diffs"][0]["diff"] == "0.01"
