from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.modules.coffee import receipt_service as service


@pytest.mark.parametrize("finance_status, total, offset", [(None, 5, 1), ("completed", 2, 1)])
def test_purchase_list_serializes_only_page_but_counts_all_matching_receipts(
    monkeypatch, finance_status, total, offset
):
    sources = [SimpleNamespace(id=10), SimpleNamespace(id=20)]
    summaries = {
        10: SimpleNamespace(overall_status="completed", invoice_status="linked", personal_payment_status="paid"),
        20: SimpleNamespace(overall_status="pending", invoice_status="missing", personal_payment_status="unpaid"),
    }
    groups = [(10, "posted", 2), (20, "posted", 1), (20, "draft", 2)]
    source_rows = [(sources[0], None, Decimal("100.00")), (sources[1], None, Decimal("200.00"))]
    page_row = object()
    queried = []
    batch_calls = []

    class FakeSession:
        def execute(self, stmt):
            sql = str(stmt)
            if "GROUP BY" in sql:
                return SimpleNamespace(all=lambda: groups)
            assert "FROM purchase_sources" in sql
            return SimpleNamespace(all=lambda: source_rows)

        def scalars(self, stmt):
            queried.append(stmt)
            data = {1: []}.get(len(queried), [page_row])
            return SimpleNamespace(all=lambda: data)

    def finance_batch(_, batch_sources, links_by_source, purchase_costs, **kwargs):
        assert [s.id for s in batch_sources] == [10, 20]
        assert links_by_source == {}
        assert purchase_costs == {10: Decimal("100.00"), 20: Decimal("200.00")}
        batch_calls.append([s.id for s in batch_sources])
        return summaries

    def serialize(_, rows, **kwargs):
        assert rows == [page_row]
        assert kwargs["finance_summaries"] == summaries
        return []

    monkeypatch.setattr(service, "build_reconciliation_summaries_batch", finance_batch)
    monkeypatch.setattr(service, "serialize_direct_goods_receipts", serialize)

    result = service.list_direct_goods_receipts(FakeSession(), finance_status=finance_status, page=2, page_size=1)
    assert result.total == total
    assert result.posted_count == (2 if finance_status else 3)
    assert result.draft_count == (0 if finance_status else 2)
    assert result.incomplete_finance_count == (0 if finance_status else 3)
    assert result.missing_invoice_count == (0 if finance_status else 1)
    assert result.missing_personal_payment_count == (0 if finance_status else 1)
    assert batch_calls == [[10, 20]]
    sql = str(queried[-1].compile(compile_kwargs={"literal_binds": True}))
    assert f"LIMIT 1 OFFSET {offset}" in sql
    if finance_status:
        assert "purchase_source_id IN (10)" in sql
