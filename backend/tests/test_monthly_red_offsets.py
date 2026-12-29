from datetime import date
from decimal import Decimal

import pytest

from app.modules.ledger.monthly_bookkeeper import _filter_red_blue_pairs


def invoice(key, total, tax, **kwargs):
    return dict(id=key, invoice_no=str(key), currency_code="CNY", issue_date=date(2026, 12, 15),
                counterparty_name="酒店", is_red=total < 0, total_amount=Decimal(total),
                tax_amount=Decimal(tax), amount_excl_tax=Decimal(total - tax), **kwargs)


@pytest.mark.parametrize("reference", [
    {"original_invoice_id": 2},
    {"original_invoice_no": "2"},
    {"remark": "被红冲蓝字数电发票号码：2"},
])
def test_reissued_invoice_stays_in_preview(reference):
    rows = [invoice(1, 2000, 113), invoice(2, 2000, 113), invoice(3, -2000, -113, **reference)]
    skipped, warnings = [], []
    assert _filter_red_blue_pairs(rows, "进项", skipped, warnings) == [rows[0]]
    assert skipped[0]["invoice_ids"] == [2, 3]
    assert not warnings


@pytest.mark.parametrize("blues,reference", [
    ([invoice(1, 100, 6), invoice(2, 100, 6)], {}),
    ([invoice(1, 100, 6)], {"original_invoice_id": 999}),
    ([invoice(1, 100, 6)], {"original_invoice_no": "999"}),
    ([invoice(1, 100, 5)], {}),
])
def test_unresolved_red_does_not_remove_unrelated_sales(blues, reference):
    skipped, warnings = [], []
    rows = blues + [invoice(3, -100, -6, **reference)]
    assert _filter_red_blue_pairs(rows, "销项", skipped, warnings) == blues
    assert skipped[0]["invoice_ids"] == [3]
    assert len(warnings) == 1


def test_split_reds_net_only_once_and_only_in_full():
    blue = invoice(1, 100, 6)
    red_a = invoice(2, -40, -2, original_invoice_id=1)
    red_b = invoice(3, -60, -4, original_invoice_id=1)
    assert _filter_red_blue_pairs([blue, red_a], "进项", [], []) == [blue]
    skipped = []
    assert _filter_red_blue_pairs([blue, red_a, red_b], "进项", skipped, []) == []
    assert skipped[0]["invoice_ids"] == [1, 2, 3]
    assert len(skipped) == 1


def test_unique_unlinked_match_does_not_take_an_explicit_original():
    blue = invoice(1, 100, 6)
    loose = invoice(2, -100, -6)
    exact = invoice(3, -100, -6, original_invoice_id=1)
    assert _filter_red_blue_pairs([blue, loose], "进项", [], []) == []
    skipped = []
    _filter_red_blue_pairs([blue, loose, exact], "进项", skipped, [])
    assert [s["invoice_ids"] for s in skipped] == [[1, 3], [2]]


def test_cross_period_message_identifies_already_linked_blue():
    red = invoice(3, -100, -6, original_invoice_id=999, linked_blue_no="20261127001",
                  linked_blue_date=date(2026, 11, 27))
    warnings = []
    _filter_red_blue_pairs([red], "进项", [], warnings)
    assert "已关联 2026-11-27 蓝票 20261127001" in warnings[0]
