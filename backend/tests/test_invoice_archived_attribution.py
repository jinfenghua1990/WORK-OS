from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.core.errors import AppError
from app.modules.business_bridge import router as bridge
from app.modules.treasury import service as treasury_service


def _invoice(**overrides):
    defaults = {
        "id": 101,
        "entity_id": 1,
        "direction": "input",
        "invoice_no": "263120000001",
        "invoice_code": "",
        "invoice_type": "数电普票",
        "is_red": False,
        "original_invoice_id": None,
        "original_invoice_no": None,
        "issue_date": date(2026, 9, 15),
        "period_ym": "2026-09",
        "party_id": None,
        "counterparty_name": "测试供应商",
        "currency_code": "CNY",
        "exchange_rate": Decimal("1"),
        "amount_excl_tax": Decimal("100.00"),
        "tax_amount": Decimal("13.00"),
        "total_amount": Decimal("113.00"),
        "base_amount_excl_tax": Decimal("100.00"),
        "base_tax_amount": Decimal("13.00"),
        "base_total_amount": Decimal("113.00"),
        "tax_status": "pending",
        "tax_cert_period_ym": None,
        "tax_cert_note": "",
        "business_line_id": None,
        "project_id": None,
        "journal_entry_id": None,
        "source_order_refs": [],
        "remark": "",
        "import_batch_id": None,
        "evidence_file_id": None,
        "created_at": datetime(2026, 9, 15, tzinfo=timezone.utc),
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _actor():
    return SimpleNamespace(id=1, username="jinfenghua", roles={"owner"}, ip_address="127.0.0.1")


def test_archived_unassigned_invoice_allows_supplementary_allocation_without_mutating_invoice(monkeypatch):
    inv = _invoice(business_line_id=None)
    db = MagicMock()
    db.scalars.return_value.all.return_value = []
    monkeypatch.setattr("app.modules.ledger.archive_cutover.START", "2026-10")
    monkeypatch.setattr("app.modules.ledger.archive_cutover.enabled", lambda _db, eid: eid == 1)

    with (
        patch.object(bridge, "version", return_value=0),
        patch.object(bridge, "ensure_period_open") as ensure_open,
        patch("app.modules.ledger.historical_subject_snapshot.guard_posted_invoice_refs") as guard_refs,
        patch.object(bridge, "active_line", return_value=SimpleNamespace(id=4, code="shared", is_active=True)),
        patch.object(bridge, "allocations", return_value=[]),
        patch.object(bridge, "guard_reimbursement"),
        patch.object(bridge, "classifications", return_value=[]),
        patch.object(bridge, "inherit_red_claims", return_value=[]),
        patch.object(bridge, "bump") as bump,
        patch.object(bridge, "audit") as audit,
        patch("app.core.finance_hooks.emit_finance_evidence") as emit_evidence,
    ):
        bridge.assign_whole_invoice(db, inv, 4, _actor())

    ensure_open.assert_not_called()
    guard_refs.assert_called_once_with(db, [inv])
    assert inv.business_line_id is None
    bump.assert_called_once_with(db, 101, 0)
    audit.assert_called_once()
    assert audit.call_args.args[2] == "invoice.allocate"
    assert audit.call_args.args[5]["archived_supplementary"] is True
    emit_evidence.assert_not_called()


def test_archived_invoice_blocks_clearing_and_overwriting(monkeypatch):
    monkeypatch.setattr("app.modules.ledger.archive_cutover.START", "2026-10")
    monkeypatch.setattr("app.modules.ledger.archive_cutover.enabled", lambda _db, eid: eid == 1)
    db = MagicMock()

    with (
        patch.object(bridge, "version", return_value=0),
        patch("app.modules.ledger.historical_subject_snapshot.guard_posted_invoice_refs"),
        patch.object(bridge, "active_line", return_value=SimpleNamespace(id=4, code="shared", is_active=True)),
    ):
        # Clearing attribution on an archived invoice is rejected.
        inv_clear = _invoice(business_line_id=None)
        with patch.object(bridge, "allocations", return_value=[]):
            with pytest.raises(AppError) as exc_clear:
                bridge.assign_whole_invoice(db, inv_clear, None, _actor())
            assert exc_clear.value.code == "ARCHIVED_PERIOD"

        # Existing active allocation on an archived invoice cannot be overwritten.
        inv_existing = _invoice(business_line_id=None)
        with patch.object(bridge, "allocations", return_value=[{"id": 1, "business_line_id": 2, "net": Decimal("100.00"), "tax": Decimal("13.00")}]):
            with pytest.raises(AppError) as exc_alloc:
                bridge.assign_whole_invoice(db, inv_existing, 4, _actor())
            assert exc_alloc.value.code == "ARCHIVED_PERIOD"

        # Legacy business_line_id on an archived invoice is also preserved.
        inv_legacy = _invoice(business_line_id=2)
        with patch.object(bridge, "allocations", return_value=[]):
            with pytest.raises(AppError) as exc_legacy:
                bridge.assign_whole_invoice(db, inv_legacy, 4, _actor())
            assert exc_legacy.value.code == "ARCHIVED_PERIOD"


def test_default_locked_invoice_still_blocks_archived_period(monkeypatch):
    inv = _invoice()
    db = MagicMock()
    db.execute.return_value.scalar_one_or_none.return_value = inv
    monkeypatch.setattr("app.modules.ledger.archive_cutover.START", "2026-10")
    monkeypatch.setattr("app.modules.ledger.archive_cutover.enabled", lambda _db, eid: eid == 1)

    with patch.object(bridge, "lock_invoice_families"):
        with pytest.raises(AppError) as exc:
            bridge.invoice(db, 101, True)
        assert exc.value.code == "ARCHIVED_PERIOD"

        assert bridge.invoice(db, 101, True, check_archive=False) is inv


def test_serialize_invoices_resolves_archived_single_allocation_business_line():
    inv = _invoice(id=202, business_line_id=None)
    db = MagicMock()
    db.execute.side_effect = [
        MagicMock(scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=[])))),
        MagicMock(all=MagicMock(return_value=[])),
        MagicMock(all=MagicMock(return_value=[(202, 4, Decimal("100.00"), Decimal("13.00"))])),
    ]
    with patch.object(treasury_service, "_get_currency_map", return_value={"CNY": 2}):
        result = treasury_service.serialize_invoices(db, [inv])

    assert len(result) == 1
    assert result[0].business_line_id == 4
    assert inv.business_line_id is None


def test_blue_invoice_attribution_propagates_to_linked_unassigned_red(monkeypatch):
    blue = _invoice(id=155, is_red=False, business_line_id=None)
    red = _invoice(
        id=154,
        is_red=True,
        original_invoice_id=155,
        original_invoice_no="24442000000074405338",
        amount_excl_tax=Decimal("-100.00"),
        tax_amount=Decimal("-13.00"),
        total_amount=Decimal("-113.00"),
        business_line_id=None,
    )
    db = MagicMock()
    db.scalars.side_effect = [
        MagicMock(all=MagicMock(return_value=[])),     # coffee_lines for blue
        MagicMock(all=MagicMock(return_value=[red])),  # linked_reds for blue
        MagicMock(all=MagicMock(return_value=[])),     # coffee_lines for red
    ]
    monkeypatch.setattr("app.modules.ledger.archive_cutover.START", "2026-10")
    monkeypatch.setattr("app.modules.ledger.archive_cutover.enabled", lambda _db, eid: eid == 1)

    alloc_state = {155: [], 154: []}
    def fake_allocs(_db, iid):
        return list(alloc_state[iid])

    audited = []
    def fake_audit(_db, _u, action, iid, _before, after):
        audited.append((iid, action, after))
        alloc_state[iid] = [{"business_line_id": after["allocations"][0]["business_line_id"]}]

    with (
        patch.object(bridge, "version", return_value=0),
        patch("app.modules.ledger.historical_subject_snapshot.guard_posted_invoice_refs"),
        patch.object(bridge, "active_line", return_value=SimpleNamespace(id=4, code="shared", is_active=True)),
        patch.object(bridge, "allocations", side_effect=fake_allocs),
        patch.object(bridge, "guard_reimbursement"),
        patch.object(bridge, "classifications", return_value=[]),
        patch.object(bridge, "inherit_red_claims", return_value=[]),
        patch.object(bridge, "bump"),
        patch.object(bridge, "audit", side_effect=fake_audit),
    ):
        bridge.assign_whole_invoice(db, blue, 4, _actor(), manual=True)

    assert [row[0] for row in audited] == [155, 154]
    assert audited[1][2]["reason"] == "红票自动跟随原蓝票归属"


@pytest.mark.parametrize("status,journal_id", [("void", None), ("pending", 42)])
def test_manual_label_on_inactive_or_posted_invoice_never_auto_claims(status, journal_id):
    inv = _invoice(period_ym="2026-12", issue_date=date(2026, 12, 1), tax_status=status, journal_entry_id=journal_id)
    db = MagicMock()
    db.scalars.return_value.all.return_value = []
    with (
        patch.object(bridge, "_is_archived_invoice", return_value=False),
        patch.object(bridge, "version", return_value=0),
        patch.object(bridge, "active_line", return_value=SimpleNamespace(id=4, code="coffee")),
        patch.object(bridge, "allocations", return_value=[]),
        patch.object(bridge, "guard_reimbursement"),
        patch.object(bridge, "inherit_red_claims") as inherit,
        patch.object(bridge, "bump"),
        patch.object(bridge, "audit") as audit,
        patch("app.core.finance_hooks.emit_finance_evidence") as emit,
    ):
        bridge.assign_whole_invoice(db, inv, 4, _actor(), manual=True)
        assert inv.business_line_id == 4
        assert inv.tax_status == status and inv.journal_entry_id == journal_id
        assert audit.call_args.args[5]["owner_label_only"]
        inherit.assert_not_called()
        emit.assert_not_called()
        with pytest.raises(AppError):
            bridge.guard(db, inv, 0, check_period_open=False)
