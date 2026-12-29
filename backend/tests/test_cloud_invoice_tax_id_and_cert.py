"""Unit tests for counterparty tax ID sync, input VAT certification (same-period & cross-period),
idempotent incremental sync, dry-run/apply backfill, preview/serialization contracts, and LemonRead helpers.

All tests run purely in-memory with zero production DB or live LemonCloud access.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.core.database import get_db
from app.core.errors import AppError, register_exception_handlers
from app.modules.foundation.deps import CurrentUser, get_current_user
from app.modules.foundation.models import Party
from app.modules.tax_integration import cloud_invoice_import as importer
from app.modules.tax_integration import cloud_invoice_metadata_backfill as backfill
from app.modules.tax_integration import daily_invoice_sync as daily_sync
from app.modules.tax_integration import lemon_read
from app.modules.tax_integration.router import router as tax_router
from app.modules.treasury import invoice_preview
from app.modules.treasury import service as treasury_service
from app.modules.treasury.models import Invoice


class InMemoryInvoiceDb:
    """Minimal in-memory SQLAlchemy-like Session stub for Invoice + Party unit tests."""

    def __init__(self, *, invoices: list[Invoice] | None = None, parties: list[Party] | None = None):
        self.invoices: dict[int, Invoice] = {inv.id: inv for inv in (invoices or [])}
        self.parties: dict[int, Party] = {p.id: p for p in (parties or [])}
        self._next_party_id = max(self.parties.keys(), default=100) + 1
        self.commits = 0
        self.rollbacks = 0
        self.flushes = 0
        self.added_audits: list[object] = []

    def get(self, model, pk):
        if model is Invoice:
            return self.invoices.get(int(pk))
        if model is Party:
            return self.parties.get(int(pk))
        return None

    def execute(self, stmt):
        res = MagicMock()
        res.one.return_value = (1,)
        return res

    def flush(self):
        self.flushes += 1

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def add(self, obj):
        if isinstance(obj, Party):
            if obj.id is None:
                obj.id = self._next_party_id
                self._next_party_id += 1
            self.parties[obj.id] = obj
        else:
            self.added_audits.append(obj)

    def _compile_params(self, stmt) -> tuple[str, dict]:
        compiled = stmt.compile()
        return str(compiled), dict(compiled.params)

    def scalar(self, stmt):
        sql, params = self._compile_params(stmt)
        where = sql.split("WHERE", 1)[1] if "WHERE" in sql else ""
        if "FROM parties" in sql:
            if "parties.code" in where:
                code = params.get("code_1")
                for p in self.parties.values():
                    if p.code == code:
                        return p.id
                return None
            if "parties.normalized_tax_id" in where:
                norm_tid = params.get("normalized_tax_id_1")
                eid = params.get("entity_id_1")
                exclude_id = params.get("id_1")
                for p in self.parties.values():
                    if (
                        norm_tid is not None
                        and p.normalized_tax_id == norm_tid
                        and p.entity_id in (eid, None)
                        and (exclude_id is None or p.id != exclude_id)
                    ):
                        return p.id
                return None
        return None

    def scalars(self, stmt):
        sql, params = self._compile_params(stmt)
        where = sql.split("WHERE", 1)[1] if "WHERE" in sql else ""
        if "FROM invoices" in sql:
            eid = params.get("entity_id_1")
            direction = params.get("direction_1")
            nos = None
            for k, v in params.items():
                if k.startswith("invoice_no"):
                    nos = set(v) if isinstance(v, (list, tuple, set)) else {v}
            return [
                inv
                for inv in self.invoices.values()
                if (eid is None or inv.entity_id == eid)
                and (direction is None or inv.direction == direction)
                and (nos is None or inv.invoice_no in nos)
            ]
        if "FROM parties" in sql:
            eid = params.get("entity_id_1")
            if "parties.normalized_tax_id" in where:
                norm_tid = params.get("normalized_tax_id_1")
                return [
                    p
                    for p in self.parties.values()
                    if norm_tid is not None
                    and p.normalized_tax_id == norm_tid
                    and p.entity_id in (eid, None)
                ]
            if "lower(btrim(parties.name))" in where:
                lower_name = next(
                    (v for k, v in params.items() if k != "entity_id_1" and isinstance(v, str)),
                    None,
                )
                return [
                    p
                    for p in self.parties.values()
                    if lower_name is not None
                    and p.entity_id in (eid, None)
                    and (p.name or "").strip().lower() == lower_name
                ]
        return []


def _actor() -> CurrentUser:
    return CurrentUser(
        id=1,
        username="owner",
        display_name="Owner",
        email="owner@example.com",
        roles=frozenset({"owner"}),
        ip_address="127.0.0.1",
    )


def _make_invoice(
    *,
    inv_id: int,
    entity_id: int = 1,
    direction: str = "input",
    invoice_no: str = "23310001",
    issue_date: date = date(2023, 9, 25),
    counterparty_name: str = "杭州咖啡豆有限公司",
    party_id: int | None = None,
    amount_excl_tax: Decimal = Decimal("100.00"),
    tax_amount: Decimal = Decimal("13.00"),
    total_amount: Decimal = Decimal("113.00"),
    is_red: bool = False,
    tax_status: str = "pending",
    tax_cert_period_ym: str | None = None,
    tax_cert_note: str = "",
) -> Invoice:
    inv = Invoice(
        entity_id=entity_id,
        direction=direction,
        invoice_no=invoice_no,
        invoice_code="",
        invoice_type="数电专用发票" if direction == "input" else "数电普通发票",
        is_red=is_red,
        original_invoice_id=None,
        original_invoice_no=None,
        issue_date=issue_date,
        period_ym=issue_date.strftime("%Y-%m"),
        party_id=party_id,
        counterparty_name=counterparty_name,
        currency_code="CNY",
        exchange_rate=Decimal("1.00000000"),
        amount_excl_tax=amount_excl_tax,
        tax_amount=tax_amount,
        total_amount=total_amount,
        base_amount_excl_tax=amount_excl_tax,
        base_tax_amount=tax_amount,
        base_total_amount=total_amount,
        tax_status=tax_status,
        tax_cert_period_ym=tax_cert_period_ym,
        tax_cert_note=tax_cert_note,
        source_order_refs=[],
        remark="",
        source_system="ningmengyun_acc",
        source_key=f"{direction}:{invoice_no}",
        created_by=1,
    )
    inv.id = inv_id
    inv.created_at = datetime(2023, 9, 26, 0, 0, tzinfo=timezone.utc)
    return inv


def _make_party(
    *,
    party_id: int,
    entity_id: int | None = 1,
    code: str = "P-001",
    name: str = "杭州咖啡豆有限公司",
    tax_id: str | None = None,
    roles: list[str] | None = None,
) -> Party:
    p = Party(
        entity_id=entity_id,
        code=code,
        name=name,
        party_roles=roles if roles is not None else ["supplier"],
        tax_id=tax_id,
        normalized_tax_id=tax_id.upper() if tax_id else None,
        default_currency="CNY",
        is_active=True,
        created_by=1,
    )
    p.id = party_id
    return p


# ---------------------------------------------------------------------------
# 1. Counterparty tax ID & input VAT cert parsing
# ---------------------------------------------------------------------------


def test_extract_counterparty_tax_id_normalizes_and_handles_natural_persons():
    assert importer.extract_counterparty_tax_id({"纳税人识别号": " 91330100-ma27x12345 "}) == "91330100MA27X12345"
    assert importer.extract_counterparty_tax_id({"taxpayerNumber": "91110000MA0012345X"}) == "91110000MA0012345X"
    for empty_val in (None, "", " ", "-", "--", "—", "无", "None", "000000000000000", "123"):
        assert importer.extract_counterparty_tax_id({"纳税人识别号": empty_val}) is None


def test_extract_input_tax_cert_same_period_cross_period_and_edge_cases():
    # Same-period certification (issued 2023-09, certified 2023-09)
    same = importer.extract_input_tax_cert(
        {
            "发票状态": "正常",
            "开票日期": "2023-09-15",
            "认证日期": "2023-09-20",
            "税款所属期": "2023-09",
            "合计税额": "13.00",
            "有效抵扣税额": "13.00",
        },
        "input",
    )
    assert same["tax_status"] == "verified_deductible"
    assert same["tax_cert_period_ym"] == "2023-09"
    assert same["tax_cert_date"] == "2023-09-20"
    assert "2023-09" in same["tax_cert_note"]

    # Cross-period certification (issued 2023-09, certified in 2023-10 tax period)
    cross = importer.extract_input_tax_cert(
        {
            "发票状态": "正常",
            "开票日期": "2023-09-28",
            "认证日期": "2023-10-08",
            "税款所属期": "2023-10",
            "合计税额": "13.00",
            "有效抵扣税额": "13.00",
        },
        "input",
    )
    assert cross["tax_status"] == "verified_deductible"
    assert cross["tax_cert_period_ym"] == "2023-10"
    assert cross["tax_cert_date"] == "2023-10-08"

    # Filing-window certification (certified on 2023-10-08 but tax period is 2023-09) -> prefers 税款所属期
    prior_window = importer.extract_input_tax_cert(
        {
            "发票状态": "正常",
            "认证日期": "2023-10-08",
            "税款所属期": "2023年9月",
            "合计税额": "13.00",
        },
        "input",
    )
    assert prior_window["tax_status"] == "verified_deductible"
    assert prior_window["tax_cert_period_ym"] == "2023-09"

    # Non-deductible certified input invoice (有效抵扣税额 = 0 while 合计税额 > 0)
    non_deduct = importer.extract_input_tax_cert(
        {
            "发票状态": "正常",
            "税款所属期": "202310",
            "合计税额": "13.00",
            "有效抵扣税额": "0.00",
        },
        "input",
    )
    assert non_deduct["tax_status"] == "non_deductible"
    assert non_deduct["tax_cert_period_ym"] == "2023-10"

    # Red input invoice certified in 2023-10 with negative tax & negative deduction tax
    red_cert = importer.extract_input_tax_cert(
        {
            "发票状态": "正常",
            "税款所属期": "2023-10",
            "合计税额": "-13.00",
            "有效抵扣税额": "-13.00",
        },
        "input",
    )
    assert red_cert["tax_status"] == "verified_deductible"
    assert red_cert["tax_cert_period_ym"] == "2023-10"

    # Uncertified / placeholder dates -> stays pending (None)
    uncert = importer.extract_input_tax_cert(
        {"发票状态": "正常", "认证日期": "0001-01-01", "税款所属期": "0001-01", "合计税额": "13.00"},
        "input",
    )
    assert uncert["tax_status"] is None
    assert uncert["tax_cert_period_ym"] is None

    # Output invoices never receive input VAT certification metadata
    out_cert = importer.extract_input_tax_cert(
        {"发票状态": "正常", "税款所属期": "2023-10", "认证日期": "2023-10-12", "合计税额": "13.00"},
        "output",
    )
    assert out_cert["tax_status"] is None
    assert out_cert["tax_cert_period_ym"] is None

    # Void input invoices never derive certified status
    void_cert = importer.extract_input_tax_cert(
        {"发票状态": "已作废", "税款所属期": "2023-10", "合计税额": "13.00"},
        "input",
    )
    assert void_cert["tax_status"] is None


def test_normalize_preserves_tax_id_and_cross_period_cert_and_allows_natural_person_output():
    in_header = {
        "发票状态": "正常",
        "开票日期": "2023-09-28",
        "供应商名称": "杭州咖啡豆有限公司",
        "纳税人识别号": "91330100MA27X12345",
        "认证日期": "2023-10-08",
        "税款所属期": "2023-10",
        "有效抵扣税额": "13.00",
        "发票种类": "数电专用发票",
        "发票代码": "",
        "合计金额": "100.00",
        "合计税额": "13.00",
        "价税合计": "113.00",
    }
    in_lines = [
        {"发票号码": "23310001", "开票日期": "2023-09-28", "ename": "咖啡豆", "taxRateText": "13%", "金额": "100.00", "税额": "13.00"}
    ]
    snap_in = importer.normalize(1, "input", 202309, "23310001", in_header, in_lines)
    assert snap_in["counterparty_tax_id"] == "91330100MA27X12345"
    assert snap_in["tax_status"] == "verified_deductible"
    assert snap_in["tax_cert_period_ym"] == "2023-10"
    assert snap_in["issue_date"] == "2023-09-28"

    # Natural person output invoice without tax ID
    out_header = {
        "发票状态": "正常",
        "开票日期": "2023-10-05",
        "客户名称": "个人",
        "纳税人识别号": "",
        "发票种类": "数电普通发票",
        "发票代码": "",
        "合计金额": "88.50",
        "合计税额": "11.50",
        "价税合计": "100.00",
    }
    out_lines = [
        {"发票号码": "23310099", "开票日期": "2023-10-05", "ename": "速溶咖啡", "taxRateText": "13%", "金额": "88.50", "税额": "11.50"}
    ]
    snap_out = importer.normalize(1, "output", 202310, "23310099", out_header, out_lines)
    assert "counterparty_tax_id" not in snap_out
    assert "tax_status" not in snap_out
    assert "tax_cert_period_ym" not in snap_out
    assert snap_out["total"] == "100.00"


# ---------------------------------------------------------------------------
# 2. Backfill dry-run, apply, idempotency, natural person & conflict guards
# ---------------------------------------------------------------------------


def test_backfill_dry_run_then_apply_is_idempotent_and_preserves_conflicts():
    # Local invoices:
    # 1) Input blue issued 2023-09, certified cross-period 2023-10, new supplier tax ID
    inv_cross = _make_invoice(
        inv_id=1,
        direction="input",
        invoice_no="IN-CROSS-1",
        issue_date=date(2023, 9, 28),
        counterparty_name="杭州咖啡豆有限公司",
    )
    # 2) Input blue issued 2023-10, certified same-period 2023-10, SAME supplier tax ID (should reuse party!)
    inv_same = _make_invoice(
        inv_id=2,
        direction="input",
        invoice_no="IN-SAME-2",
        issue_date=date(2023, 10, 12),
        counterparty_name="杭州咖啡豆有限公司",
    )
    # 3) Input invoice matching existing Party by name (with empty tax_id -> should backfill Party.tax_id)
    existing_party_no_tax = _make_party(party_id=50, code="SUP-50", name="上海包装厂", tax_id=None)
    inv_existing_party = _make_invoice(
        inv_id=3,
        direction="input",
        invoice_no="IN-NAME-3",
        issue_date=date(2023, 10, 15),
        counterparty_name="上海包装厂",
        party_id=None,
    )
    # 4) Input invoice with conflicting manual tax_status (non_deductible) vs cloud (verified_deductible) -> conflict!
    inv_conflict = _make_invoice(
        inv_id=4,
        direction="input",
        invoice_no="IN-CONF-4",
        issue_date=date(2023, 10, 18),
        counterparty_name="冲突供应商",
        tax_status="non_deductible",
        tax_cert_period_ym="2023-10",
    )
    # 5) Output invoice to natural person (no tax ID) -> party_id must remain None, no junk party created!
    inv_person = _make_invoice(
        inv_id=5,
        direction="output",
        invoice_no="OUT-PERSON-5",
        issue_date=date(2023, 10, 20),
        counterparty_name="个人",
    )
    # 6) Output invoice to corporate customer (same tax ID as supplier -> merges customer role!)
    inv_corp_out = _make_invoice(
        inv_id=6,
        direction="output",
        invoice_no="OUT-CORP-6",
        issue_date=date(2023, 10, 21),
        counterparty_name="杭州咖啡豆有限公司",
    )
    # 7) Input invoice whose cloud total disagrees with local total -> safety guard skips!
    inv_amt_mismatch = _make_invoice(
        inv_id=7,
        direction="input",
        invoice_no="IN-MISMATCH-7",
        issue_date=date(2023, 10, 22),
        counterparty_name="金额差异供应商",
        total_amount=Decimal("113.00"),
    )

    db = InMemoryInvoiceDb(
        invoices=[inv_cross, inv_same, inv_existing_party, inv_conflict, inv_person, inv_corp_out, inv_amt_mismatch],
        parties=[existing_party_no_tax],
    )
    entity = SimpleNamespace(id=1, name="测试主体")
    actor = _actor()

    headers_by_dir = {
        "input": [
            {
                "发票号码": "IN-CROSS-1",
                "开票日期": "2023-09-28",
                "供应商名称": "杭州咖啡豆有限公司",
                "纳税人识别号": "91330100MA27X12345",
                "认证日期": "2023-10-08",
                "税款所属期": "2023-10",
                "有效抵扣税额": "13.00",
                "价税合计": "113.00",
                "发票状态": "正常",
            },
            {
                "发票号码": "IN-SAME-2",
                "开票日期": "2023-10-12",
                "供应商名称": "杭州咖啡豆有限公司",
                "纳税人识别号": "91330100MA27X12345",
                "认证日期": "2023-10-15",
                "税款所属期": "2023-10",
                "有效抵扣税额": "13.00",
                "价税合计": "113.00",
                "发票状态": "正常",
            },
            {
                "发票号码": "IN-NAME-3",
                "开票日期": "2023-10-15",
                "供应商名称": "上海包装厂",
                "纳税人识别号": "91310100MA11111111",
                "价税合计": "113.00",
                "发票状态": "正常",
            },
            {
                "发票号码": "IN-CONF-4",
                "开票日期": "2023-10-18",
                "供应商名称": "冲突供应商",
                "纳税人识别号": "91330100MA99999999",
                "税款所属期": "2023-10",
                "有效抵扣税额": "13.00",
                "价税合计": "113.00",
                "发票状态": "正常",
            },
            {
                "发票号码": "IN-MISMATCH-7",
                "开票日期": "2023-10-22",
                "供应商名称": "金额差异供应商",
                "纳税人识别号": "91330100MA88888888",
                "税款所属期": "2023-10",
                "价税合计": "226.00",
                "发票状态": "正常",
            },
        ],
        "output": [
            {
                "发票号码": "OUT-PERSON-5",
                "开票日期": "2023-10-20",
                "客户名称": "个人",
                "纳税人识别号": "",
                "价税合计": "113.00",
                "发票状态": "正常",
            },
            {
                "发票号码": "OUT-CORP-6",
                "开票日期": "2023-10-21",
                "客户名称": "杭州咖啡豆有限公司",
                "纳税人识别号": "91330100MA27X12345",
                "价税合计": "113.00",
                "发票状态": "正常",
            },
        ],
    }

    # --- Pass 1: DRY RUN (must not mutate DB, invoices, parties, or commit) ---
    dry = backfill.backfill_cloud_invoice_metadata(
        db, entity, actor, dry_run=True, headers_by_direction=headers_by_dir
    )
    assert dry["dry_run"] is True
    assert dry["matched_local_invoices"] == 7
    assert dry["updated_invoices"] == 5  # inv_cross, inv_same, inv_existing_party, inv_conflict (tax_id linked), inv_corp_out
    assert dry["parties_created_count"] == 2  # 杭州咖啡豆 (deduplicated across 3 invoices!) + 冲突供应商
    assert dry["tax_id_party_updated_count"] == 1  # 上海包装厂
    assert dry["natural_person_no_tax_id_count"] == 1
    assert dry["cert_updated_count"] == 2  # inv_cross + inv_same
    assert dry["cross_period_cert_count"] == 1  # inv_cross (2023-09 -> 2023-10)
    assert dry["conflict_count"] == 2  # inv_conflict cert mismatch + inv_amt_mismatch amount mismatch
    assert db.commits == 0
    assert len(db.parties) == 1  # still only existing_party_no_tax!
    assert existing_party_no_tax.tax_id is None
    assert inv_cross.party_id is None and inv_cross.tax_status == "pending" and inv_cross.tax_cert_period_ym is None

    # --- Pass 2: APPLY ---
    with patch.object(backfill, "invalidate_cache") as mock_inv_cache:
        applied = backfill.backfill_cloud_invoice_metadata(
            db, entity, actor, dry_run=False, headers_by_direction=headers_by_dir
        )
    assert applied["dry_run"] is False
    assert applied["updated_invoices"] == 5
    assert applied["parties_created_count"] == 2
    assert applied["cert_updated_count"] == 2
    assert applied["cross_period_cert_count"] == 1
    assert applied["conflict_count"] == 2
    assert db.commits == 1
    mock_inv_cache.assert_called_once_with("foundation:parties")

    # Verify cross-period input invoice
    assert inv_cross.period_ym == "2023-09"
    assert inv_cross.tax_status == "verified_deductible"
    assert inv_cross.tax_cert_period_ym == "2023-10"
    assert inv_cross.party_id is not None
    bean_party = db.parties[inv_cross.party_id]
    assert bean_party.normalized_tax_id == "91330100MA27X12345"
    assert set(bean_party.party_roles) == {"supplier", "customer"}
    # Same supplier reused across input & output
    assert inv_same.party_id == bean_party.id
    assert inv_corp_out.party_id == bean_party.id
    assert inv_same.tax_status == "verified_deductible"
    assert inv_same.tax_cert_period_ym == "2023-10"

    # Existing party backfilled by name
    assert existing_party_no_tax.tax_id == "91310100MA11111111"
    assert inv_existing_party.party_id == existing_party_no_tax.id

    # Natural person has NO party created and party_id stays None
    assert inv_person.party_id is None

    # Conflicting tax_status was NOT overwritten; amount-mismatched invoice was NOT touched
    assert inv_conflict.tax_status == "non_deductible"
    assert inv_amt_mismatch.party_id is None and inv_amt_mismatch.tax_status == "pending"

    # --- Pass 3: REPEAT APPLY (must be 100% idempotent -> 0 updates, 0 new parties, 0 new audits!) ---
    audits_before = len(db.added_audits)
    parties_before = len(db.parties)
    repeat = backfill.backfill_cloud_invoice_metadata(
        db, entity, actor, dry_run=False, headers_by_direction=headers_by_dir
    )
    assert repeat["updated_invoices"] == 0
    assert repeat["parties_created_count"] == 0
    assert repeat["tax_id_linked_count"] == 0
    assert repeat["cert_updated_count"] == 0
    assert repeat["unchanged_invoices"] == 6  # all 6 amount-matched invoices unchanged
    assert repeat["conflict_count"] == 2  # same 2 conflicts still reported safely
    assert len(db.parties) == parties_before
    assert len(db.added_audits) == audits_before


def test_load_snapshot_headers_supports_list_and_headers_dict(tmp_path):
    p = tmp_path / "snap.json"
    p.write_text(
        json.dumps(
            {
                "directions": {
                    "input": {"headers": [{"发票号码": "A1"}]},
                    "output": [{"发票号码": "B1"}],
                }
            }
        ),
        encoding="utf-8",
    )
    loaded = backfill._load_snapshot_headers(p)
    assert loaded == {"input": [{"发票号码": "A1"}], "output": [{"发票号码": "B1"}]}


# ---------------------------------------------------------------------------
# 3. Incremental sync duplicate enrichment & cross-period tax-period sweep
# ---------------------------------------------------------------------------


def test_daily_sync_enriches_duplicate_invoice_and_cross_period_cert_idempotently(monkeypatch):
    # Older invoice issued in 2023-09 (certified cross-period in 2023-10)
    old_cross = _make_invoice(
        inv_id=11,
        direction="input",
        invoice_no="23090001",
        issue_date=date(2023, 9, 25),
        counterparty_name="老供应商",
    )
    # Recent invoice issued in 2023-10 (already imported, now gets tax_id + cert in duplicate pass)
    recent_dup = _make_invoice(
        inv_id=12,
        direction="input",
        invoice_no="23100001",
        issue_date=date(2023, 10, 12),
        counterparty_name="当期供应商",
    )
    db = InMemoryInvoiceDb(invoices=[old_cross, recent_dup])
    entity = SimpleNamespace(id=1, name="测试主体")
    actor = _actor()

    monkeypatch.setattr(
        daily_sync.lemon_read,
        "read_finance",
        lambda ent: [{"id": 202310, "year": 2023, "month": 10}],
    )
    monkeypatch.setattr(daily_sync, "_truncated_attempts", lambda *a, **k: 0)
    monkeypatch.setattr(daily_sync, "write_audit_log", lambda *a, **k: None)
    monkeypatch.setattr(daily_sync.lemon_read, "read_recently_entered_invoice_headers", lambda *a, **k: ([], False))
    monkeypatch.setattr(
        daily_sync.lemon_read,
        "read_purchase_headers_by_tax_period",
        lambda ent, s, e: (
            [
                {
                    "发票号码": "23090001",
                    "开票日期": "2023-09-25",
                    "供应商名称": "老供应商",
                    "纳税人识别号": "91330100MAOLD00001",
                    "认证日期": "2023-10-09",
                    "税款所属期": "2023-10",
                    "有效抵扣税额": "13.00",
                    "价税合计": "113.00",
                    "发票状态": "正常",
                }
            ],
            False,
        ),
    )

    def fake_preview(db_, ent_, direction_, pid_):
        return {
            "summary": {"total": 1, "new": 0, "duplicate": 1, "mismatch": 0, "review": 0},
            "items": [
                {
                    "invoice_no": "23100001",
                    "issue_date": "2023-10-12",
                    "counterparty_name": "当期供应商",
                    "classification": "duplicate",
                    "existing_id": 12,
                    "digest": "a" * 64,
                    "_metadata_patch": {
                        "existing_id": 12,
                        "counterparty_name": "当期供应商",
                        "counterparty_tax_id": "91330100MACUR00002",
                        "tax_cert": {
                            "tax_status": "verified_deductible",
                            "tax_cert_period_ym": "2023-10",
                            "tax_cert_note": "柠檬云同步认证（税款所属期 2023-10）",
                        },
                    },
                }
            ],
            "truncated": False,
        }

    monkeypatch.setattr(daily_sync.cloud_invoice_import, "preview_period", fake_preview)

    # First sync enriches BOTH the duplicate invoice AND the cross-period older invoice
    out1 = daily_sync.sync_recent_periods(
        db=db,
        storage=None,
        entity=entity,
        actor=actor,
        months=0,
        skip_synced=True,
        recheck_recent=1,
        directions=("input",),
        delay_seconds=0,
        dry_run=False,
        include_unopened_months=False,
        entry_lookback_days=30,
    )
    assert out1["metadata_updated_count"] == 2
    assert recent_dup.tax_status == "verified_deductible"
    assert recent_dup.tax_cert_period_ym == "2023-10"
    assert recent_dup.party_id is not None
    assert db.parties[recent_dup.party_id].normalized_tax_id == "91330100MACUR00002"
    assert old_cross.period_ym == "2023-09"
    assert old_cross.tax_status == "verified_deductible"
    assert old_cross.tax_cert_period_ym == "2023-10"
    assert old_cross.party_id is not None
    assert db.parties[old_cross.party_id].normalized_tax_id == "91330100MAOLD00001"

    # Second sync is completely idempotent -> metadata_updated_count == 0
    out2 = daily_sync.sync_recent_periods(
        db=db,
        storage=None,
        entity=entity,
        actor=actor,
        months=0,
        skip_synced=True,
        recheck_recent=1,
        directions=("input",),
        delay_seconds=0,
        dry_run=False,
        include_unopened_months=False,
        entry_lookback_days=30,
    )
    assert out2["metadata_updated_count"] == 0


# ---------------------------------------------------------------------------
# 4. API serialization, simulated preview face, LemonRead helpers & backfill route
# ---------------------------------------------------------------------------


def test_serialize_invoices_and_preview_expose_counterparty_tax_id():
    inv_with_party = _make_invoice(inv_id=201, direction="input", party_id=55, tax_status="verified_deductible", tax_cert_period_ym="2023-10")
    inv_natural_person = _make_invoice(inv_id=202, direction="output", party_id=None, counterparty_name="个人")

    db = MagicMock()
    db.execute.side_effect = [
        MagicMock(scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=[])))),  # lines
        MagicMock(all=MagicMock(return_value=[])),  # union_all links/bound/red
        MagicMock(all=MagicMock(return_value=[])),  # alloc
        MagicMock(all=MagicMock(return_value=[(55, "91330100MA27X12345")])),  # parties
    ]
    with patch.object(treasury_service, "_get_currency_map", return_value={"CNY": 2}):
        dtos = treasury_service.serialize_invoices(db, [inv_with_party, inv_natural_person])

    assert dtos[0].counterparty_tax_id == "91330100MA27X12345"
    assert dtos[0].tax_status == "verified_deductible"
    assert dtos[0].tax_cert_period_ym == "2023-10"
    assert dtos[1].counterparty_tax_id is None

    # Simulated invoice face preview falls back to Party.tax_id & Entity.tax_id for cloud invoices
    entity = SimpleNamespace(id=1, name="本方公司", tax_id="91330100OWN0000001")
    party = _make_party(party_id=55, name="杭州咖啡豆有限公司", tax_id="91330100MA27X12345")
    preview_db = MagicMock()
    preview_db.get.return_value = party
    preview_db.query.return_value.filter.return_value.order_by.return_value.all.return_value = []

    face_in = invoice_preview.build(preview_db, MagicMock(), inv_with_party, entity)
    assert face_in["extra"]["seller_tax_id"] == "91330100MA27X12345"
    assert face_in["extra"]["buyer_tax_id"] == "91330100OWN0000001"

    preview_db.get.return_value = None
    face_out_person = invoice_preview.build(preview_db, MagicMock(), inv_natural_person, entity)
    assert face_out_person["extra"]["seller_tax_id"] == "91330100OWN0000001"
    assert face_out_person["extra"]["buyer_tax_id"] == ""


def test_lemon_read_tax_period_and_header_only_helpers(monkeypatch):
    monkeypatch.setattr(lemon_read, "_account", lambda entity: None)
    seen = []

    def fake_query(action, query=None, body=None):
        seen.append((action, query, body))
        return {
            "总数": 1,
            "数据列表": [
                {
                    "发票号码": "23090001",
                    "开票日期": "2023-09-28",
                    "税款所属期": "2023-10",
                    "认证日期": "2023-10-08",
                    "纳税人识别号": "91330100MA27X12345",
                }
            ],
        }

    monkeypatch.setattr(lemon_read, "_query", fake_query)
    rows, trunc = lemon_read.read_purchase_headers_by_tax_period(SimpleNamespace(id=1), "2023-10", "2023-10")
    assert not trunc and len(rows) == 1
    assert seen[0][0] == "invoice-purchase-paging-list"
    assert seen[0][2] == {"taxStartDate": "2023-10", "taxEndDate": "2023-10"}

    rows2, trunc2 = lemon_read.read_invoice_headers_by_date_range(SimpleNamespace(id=1), "output", "2023-01-01", "2023-12-31")
    assert not trunc2 and len(rows2) == 1
    assert seen[1][0] == "invoice-sales-paging-list"
    assert seen[1][2] == {"startDate": "2023-01-01", "endDate": "2023-12-31"}

    with pytest.raises(AppError) as err:
        lemon_read.read_purchase_headers_by_tax_period(SimpleNamespace(id=1), "202310", "2023-10")
    assert err.value.code == "LEMON_PERIOD_INVALID"


def test_backfill_route_guards_dry_run_confirmation_and_roles(monkeypatch):
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(tax_router)
    fake_entity = SimpleNamespace(id=1, name="测试主体", is_active=True)
    db = MagicMock()
    db.get.return_value = fake_entity
    app.dependency_overrides[get_db] = lambda: db

    # 1. finance_clerk is forbidden
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        id=2, username="clerk", display_name="Clerk", email=None, roles=frozenset({"finance_clerk"}), ip_address=None
    )
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/tax-integration/cloud-finance/invoice-metadata-backfill",
            json={"entity_id": 1, "dry_run": True},
        )
        assert res.status_code == 403

    # 2. owner dry_run=False without confirmed=True -> 422 CONFIRM_REQUIRED
    app.dependency_overrides[get_current_user] = _actor
    monkeypatch.setattr(
        backfill,
        "backfill_cloud_invoice_metadata",
        lambda *a, **kw: {"entity_id": 1, "dry_run": kw["dry_run"], "updated_invoices": 3},
    )
    with TestClient(app) as client:
        res_unconfirmed = client.post(
            "/api/v1/tax-integration/cloud-finance/invoice-metadata-backfill",
            json={"entity_id": 1, "dry_run": False, "confirmed": False},
        )
        assert res_unconfirmed.status_code == 422

        res_dry = client.post(
            "/api/v1/tax-integration/cloud-finance/invoice-metadata-backfill",
            json={"entity_id": 1, "dry_run": True},
        )
        assert res_dry.status_code == 200
        assert res_dry.json() == {"entity_id": 1, "dry_run": True, "updated_invoices": 3}


def test_confirm_batch_persists_party_tax_id_cross_period_cert_and_skips_natural_person(monkeypatch):
    db = InMemoryInvoiceDb()
    entity = SimpleNamespace(id=1, name="测试主体")
    actor = _actor()

    in_header = {
        "发票号码": "23090088",
        "发票状态": "正常",
        "开票日期": "2023-09-29",
        "供应商名称": "宁波贸易有限公司",
        "纳税人识别号": "91330200MA28X88888",
        "认证日期": "2023-10-09",
        "税款所属期": "2023-10",
        "有效抵扣税额": "13.00",
        "发票种类": "数电专用发票",
        "发票代码": "",
        "合计金额": "100.00",
        "合计税额": "13.00",
        "价税合计": "113.00",
    }
    in_lines = [
        {"发票号码": "23090088", "开票日期": "2023-09-29", "ename": "原料", "taxRateText": "13%", "金额": "100.00", "税额": "13.00"}
    ]
    preview_in = importer.classify_raw_invoices(db, entity, "input", 202309, [in_header], in_lines)
    assert preview_in["summary"]["new"] == 1
    in_digest = preview_in["items"][0]["digest"]

    out_header = {
        "发票号码": "23100077",
        "发票状态": "正常",
        "开票日期": "2023-10-05",
        "客户名称": "个人",
        "纳税人识别号": "",
        "发票种类": "数电普通发票",
        "发票代码": "",
        "合计金额": "100.00",
        "合计税额": "13.00",
        "价税合计": "113.00",
    }
    out_lines = [
        {"发票号码": "23100077", "开票日期": "2023-10-05", "ename": "咖啡", "taxRateText": "13%", "金额": "100.00", "税额": "13.00"}
    ]
    preview_out = importer.classify_raw_invoices(db, entity, "output", 202310, [out_header], out_lines)
    assert preview_out["summary"]["new"] == 1
    out_digest = preview_out["items"][0]["digest"]

    created_invoices: dict[str, Invoice] = {}
    seq = {"id": 500}

    def fake_create(db_, *, direction, payload, actor, commit, import_context=None):
        seq["id"] += 1
        inv = _make_invoice(
            inv_id=seq["id"],
            direction=direction,
            invoice_no=payload.invoice_no,
            issue_date=payload.issue_date,
            counterparty_name=payload.counterparty_name,
        )
        db_.invoices[inv.id] = inv
        created_invoices[payload.invoice_no] = inv
        return inv

    monkeypatch.setattr(importer.evidence, "archive_evidence_file", lambda *a, **kw: (SimpleNamespace(id=77), False))
    monkeypatch.setattr(importer.treasury, "create_invoice", fake_create)
    monkeypatch.setattr(importer, "restore_cloud_offsets", lambda *a, **kw: 0)

    with patch.object(importer, "invalidate_cache") as mock_inv_cache:
        res_in = importer.confirm_batch(
            db,
            None,
            entity,
            "input",
            202309,
            [{"number": "23090088", "digest": in_digest}],
            actor,
            preloaded_preview=preview_in,
        )
        assert res_in["imported_count"] == 1
        inv_in = created_invoices["23090088"]
        assert inv_in.period_ym == "2023-09"
        assert inv_in.tax_status == "verified_deductible"
        assert inv_in.tax_cert_period_ym == "2023-10"
        assert inv_in.party_id is not None
        assert db.parties[inv_in.party_id].normalized_tax_id == "91330200MA28X88888"
        mock_inv_cache.assert_called_once_with("foundation:parties")

    parties_before = len(db.parties)
    res_out = importer.confirm_batch(
        db,
        None,
        entity,
        "output",
        202310,
        [{"number": "23100077", "digest": out_digest}],
        actor,
        preloaded_preview=preview_out,
    )
    assert res_out["imported_count"] == 1
    inv_out = created_invoices["23100077"]
    assert inv_out.party_id is None
    assert inv_out.tax_status == "pending"
    assert inv_out.tax_cert_period_ym is None
    assert len(db.parties) == parties_before

