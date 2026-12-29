import pytest
from app.core.errors import AppError
from app.modules.tax_integration.cloud_invoice_import import normalize, encoded
from app.modules.tax_integration import cloud_invoice_import as importer


def sample():
    header = {"发票状态": "正常", "开票日期": "2026-10-12", "供应商名称": "供应商",
              "发票种类": "数电普通发票", "发票代码": "", "合计金额": "100.00",
              "合计税额": "13.00", "价税合计": "113.00"}
    lines = [{"发票号码": "12345678", "开票日期": "2026-10-12", "ename": "商品",
              "taxRateText": "13%", "金额": "100.00", "税额": "13.00"}]
    return header, lines


def test_normalize_snapshot():
    h, lines = sample()
    result = normalize(1, "input", 58, "12345678", h, lines)
    assert result["total"] == "113.00"
    assert result["lines"][0]["tax_rate"] == "0.13"
    assert encoded(result) == encoded(result)


def test_cloud_note_preserves_explicit_original_reference_without_linking():
    from app.modules.treasury.invoice_anomalies import extract_original_ref
    header, lines = sample()
    note = "被红冲蓝字数电发票号码: 25319166100001778795"
    header["备注"] = note
    result = normalize(1, "input", 58, "12345678", header, lines)
    assert result["source_remark"] == note
    assert extract_original_ref(importer.invoice_remark(result, "fallback")) == (None, "25319166100001778795")
    assert "original_invoice_id" not in result
    long_note = note + "x" * 1000
    header["备注"] = long_note
    result = normalize(1, "input", 58, "12345678", header, lines)
    assert result["source_remark"] == long_note
    assert importer.invoice_remark(result, "fallback") == "fallback"


def test_reject_mismatch_and_void_and_allow_red_flushed_blue():
    h, lines = sample()
    lines[0]["税额"] = "12.00"
    with pytest.raises(AppError):
        normalize(1, "input", 58, "12345678", h, lines)
    for void_status in ("已作废", "作废", "异常"):
        h, lines = sample()
        h["发票状态"] = void_status
        with pytest.raises(AppError):
            normalize(1, "input", 58, "12345678", h, lines)
    for flushed_status in ("已红冲", "全额红冲", "部分红冲"):
        h, lines = sample()
        h["发票状态"] = flushed_status
        res = normalize(1, "input", 58, "12345678", h, lines)
        assert res["is_red"] is False
        assert res["total"] == "113.00"


def test_reject_ambiguous_rate():
    h, lines = sample()
    lines[0]["taxRateText"] = "免税"
    with pytest.raises(AppError):
        normalize(1, "input", 58, "12345678", h, lines)


def test_changed_preview_cannot_be_committed(monkeypatch):
    monkeypatch.setattr(importer, "preview", lambda *args: ({}, "new-digest", None))
    with pytest.raises(AppError) as error:
        importer.confirm(None, None, type("Entity", (), {"id": 1})(), "input", 58,
                         "12345678", "old-digest", None)
    assert error.value.code == "CLOUD_INVOICE_REVIEW"


def test_confirm_links_snapshot_and_creates_local_invoice(monkeypatch):
    from types import SimpleNamespace
    h, lines = sample()
    snapshot = normalize(1, "input", 58, "12345678", h, lines)
    monkeypatch.setattr(importer, "preview", lambda *args: (snapshot, "digest", None))
    archived = []
    def archive(*args, **kwargs):
        archived.append(kwargs)
        return SimpleNamespace(id=7), False
    monkeypatch.setattr(importer.evidence, "archive_evidence_file", archive)
    def create(db, *, direction, payload, actor, commit):
        assert direction == "input" and payload.invoice_no == "12345678" and not commit
        return SimpleNamespace(id=9)
    monkeypatch.setattr(importer.treasury, "create_invoice", create)
    class Db:
        committed = False
        added = None
        def execute(self, *_): return self
        def one(self): return self
        def scalar(self, *_): return None
        def scalars(self, *_): return self
        def all(self): return []
        def flush(self): pass
        def add(self, value): self.added = value
        def commit(self): self.committed = True
    db = Db()
    result = importer.confirm(db, None, SimpleNamespace(id=1), "input", 58,
                              "12345678", "digest", SimpleNamespace(id=2))
    assert db.committed and db.added.relation_role == "cloud_snapshot"
    assert archived[0]["file_category"] == "cloud_invoice_snapshot"
    assert result == {"invoice_id": 9, "snapshot_id": 7, "original_pending": True}
def test_same_invoice_lines_checks_multiplicity_and_rate():
    from decimal import Decimal
    from types import SimpleNamespace
    from app.modules.tax_integration.cloud_invoice_import import same_invoice_lines
    source = {'item_name':'咖啡', 'amount_excl_tax':'100', 'tax_amount':'13', 'tax_rate':'0.13'}
    local = SimpleNamespace(item_name='咖啡', amount_excl_tax=Decimal('100'),
        tax_amount=Decimal('13'), tax_rate=Decimal('0.13'))
    assert same_invoice_lines([source], [local])
    assert not same_invoice_lines([source, source], [local])
    local.tax_rate = Decimal('0.06')
    assert not same_invoice_lines([source], [local])


def test_normalize_allows_valid_blue_invoice_with_discount_line():
    header = {
        "发票状态": "正常",
        "开票日期": "2026-12-12",
        "供应商名称": "餐饮公司",
        "发票种类": "数电普通发票",
        "发票代码": "",
        "合计金额": "292.04",
        "合计税额": "17.52",
        "价税合计": "309.56",
    }
    lines = [
        {"发票号码": "26310001", "开票日期": "2026-12-12", "ename": "*生产生活服务*餐费", "taxRateText": "6%", "金额": "376.42", "税额": "22.58"},
        {"发票号码": "26310001", "开票日期": "2026-12-12", "ename": "*生产生活服务*餐费", "taxRateText": "6%", "金额": "-84.38", "税额": "-5.06"},
    ]
    result = normalize(1, "input", 202612, "26310001", header, lines)
    assert result["is_red"] is False
    assert result["total"] == "309.56"
    assert len(result["lines"]) == 2
    assert result["lines"][1]["amount_excl_tax"] == "-84.38"
    assert result["lines"][1]["tax_amount"] == "-5.06"


def test_normalize_rejects_unmatched_or_excessive_blue_negative_line():
    # Negative discount line at 13% when only 6% positive line exists -> must be rejected to review
    header_cross_rate = {
        "发票状态": "正常",
        "开票日期": "2026-12-12",
        "供应商名称": "供应商",
        "发票种类": "数电普通发票",
        "发票代码": "",
        "合计金额": "90.00",
        "合计税额": "4.70",
        "价税合计": "94.70",
    }
    lines_cross_rate = [
        {"发票号码": "26310002", "开票日期": "2026-12-12", "ename": "服务A", "taxRateText": "6%", "金额": "100.00", "税额": "6.00"},
        {"发票号码": "26310002", "开票日期": "2026-12-12", "ename": "折扣B", "taxRateText": "13%", "金额": "-10.00", "税额": "-1.30"},
    ]
    with pytest.raises(AppError) as err1:
        normalize(1, "input", 202612, "26310002", header_cross_rate, lines_cross_rate)
    assert err1.value.code == "CLOUD_INVOICE_REVIEW"

    # Negative discount line exceeds positive line in the same 6% bucket -> must be rejected
    header_excess = {
        "发票状态": "正常",
        "开票日期": "2026-12-12",
        "供应商名称": "供应商",
        "发票种类": "数电普通发票",
        "发票代码": "",
        "合计金额": "80.00",
        "合计税额": "11.80",
        "价税合计": "91.80",
    }
    lines_excess = [
        {"发票号码": "26310003", "开票日期": "2026-12-12", "ename": "商品A", "taxRateText": "13%", "金额": "100.00", "税额": "13.00"},
        {"发票号码": "26310003", "开票日期": "2026-12-12", "ename": "服务B", "taxRateText": "6%", "金额": "10.00", "税额": "0.60"},
        {"发票号码": "26310003", "开票日期": "2026-12-12", "ename": "服务B折扣", "taxRateText": "6%", "金额": "-30.00", "税额": "-1.80"},
    ]
    with pytest.raises(AppError) as err2:
        normalize(1, "input", 202612, "26310003", header_excess, lines_excess)
    assert err2.value.code == "CLOUD_INVOICE_REVIEW"


def test_classify_raw_invoices_tracks_latest_issue_and_entry_dates():
    from types import SimpleNamespace

    class FakeDb:
        def scalars(self, *_):
            return []

    headers = [
        {
            "发票号码": "26310010",
            "发票状态": "正常",
            "开票日期": "2026-12-10",
            "录入日期": "2026-12-18",
            "供应商名称": "甲公司",
            "发票种类": "数电普通发票",
            "合计金额": "100.00",
            "合计税额": "6.00",
            "价税合计": "106.00",
        },
        {
            "发票号码": "26310011",
            "发票状态": "已作废",
            "开票日期": "2026-12-18",
            "录入日期": "2026-12-18",
            "供应商名称": "乙公司",
            "发票种类": "数电普通发票",
            "合计金额": "50.00",
            "合计税额": "3.00",
            "价税合计": "53.00",
        },
    ]
    entries = [
        {"发票号码": "26310010", "开票日期": "2026-12-10", "ename": "服务", "taxRateText": "6%", "金额": "100.00", "税额": "6.00"},
    ]
    res = importer.classify_raw_invoices(FakeDb(), SimpleNamespace(id=1), "input", 202612, headers, entries)
    assert res["latest_issue_date"] == "2026-12-18"
    assert res["latest_entry_date"] == "2026-12-18"
    assert res["summary"]["new"] == 1
    assert res["summary"]["review"] == 1


def test_restore_cloud_offsets_links_unique_six_month_match_and_skips_ambiguous(monkeypatch):
    from datetime import date
    from decimal import Decimal
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    red = SimpleNamespace(
        id=132,
        entity_id=1,
        direction="input",
        invoice_no="09867375",
        issue_date=date(2023, 12, 18),
        counterparty_name="北京京东金禾贸易有限公司",
        currency_code="CNY",
        amount_excl_tax=Decimal("-5157.96"),
        tax_amount=Decimal("-670.54"),
        total_amount=Decimal("-5828.50"),
        original_invoice_id=None,
        original_invoice_no=None,
        remark="开具红字增值税专用发票信息表编号1102242312077169",
    )
    blue = SimpleNamespace(
        id=608,
        entity_id=1,
        direction="input",
        invoice_no="09866134",
        invoice_code="1100232130",
        issue_date=date(2023, 11, 12),
        counterparty_name="北京京东金禾贸易有限公司",
        currency_code="CNY",
        amount_excl_tax=Decimal("5157.96"),
        tax_amount=Decimal("670.54"),
        total_amount=Decimal("5828.50"),
    )
    audits = []
    monkeypatch.setattr(
        "app.modules.foundation.service.write_audit_log",
        lambda db, **kw: audits.append(kw),
    )

    # 1. Ambiguous (2 same-amount blues within 6 months) -> must NOT auto-link
    db_amb = MagicMock()
    db_amb.scalars.side_effect = [
        MagicMock(all=MagicMock(return_value=[red])),
        MagicMock(all=MagicMock(return_value=[blue, SimpleNamespace(**{**blue.__dict__, "id": 609, "invoice_no": "09866135"})])),
    ]
    db_amb.scalar.return_value = None
    assert importer.restore_cloud_offsets(db_amb, 1, "input", SimpleNamespace(id=1, username="owner", ip_address="127.0.0.1")) == 0
    assert red.original_invoice_id is None

    # 2. Unique 6-month match -> auto-links and writes audit log
    db_uniq = MagicMock()
    db_uniq.scalars.side_effect = [
        MagicMock(all=MagicMock(return_value=[red])),
        MagicMock(all=MagicMock(return_value=[blue])),
    ]
    db_uniq.scalar.return_value = None
    assert importer.restore_cloud_offsets(db_uniq, 1, "input", SimpleNamespace(id=1, username="owner", ip_address="127.0.0.1")) == 1
    assert red.original_invoice_id == 608
    assert red.original_invoice_no == "09866134"
    assert len(audits) == 1 and audits[0]["after_snapshot"]["reason"] == "同抬头同额6个月内唯一蓝票自动关联"

@pytest.mark.parametrize("remark,stored", [
    ("原蓝字发票号码：09866134", None),
    ("对应正数发票代码：1100232130，发票号码：09866134", None),
    ("", "09866134"),
])
def test_explicit_reference_precedes_earlier_same_amount_red(monkeypatch, remark, stored):
    from datetime import date
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    common = dict(issue_date=date(2026, 12, 15), counterparty_name="酒店", currency_code="CNY")
    blue = SimpleNamespace(**common, id=1, invoice_no="09866134", invoice_code="1100232130", total_amount=100)
    loose = SimpleNamespace(**common, id=2, original_invoice_id=None, original_invoice_no=None,
                            total_amount=-100, tax_amount=-6, amount_excl_tax=-94, remark="")
    exact = SimpleNamespace(**{**vars(loose), "id": 3, "remark": remark, "original_invoice_no": stored})
    db = MagicMock()
    db.scalars.side_effect = [MagicMock(all=lambda: [loose, exact]), MagicMock(all=lambda: [blue])]
    db.scalar.side_effect = [blue, None, exact.id]
    monkeypatch.setattr("app.modules.foundation.service.write_audit_log", MagicMock())
    actor = SimpleNamespace(id=1, username="owner", ip_address="127.0.0.1")
    assert importer.restore_cloud_offsets(db, 1, "input", actor) == 1
    assert exact.original_invoice_id == blue.id
    assert loose.original_invoice_id is None
