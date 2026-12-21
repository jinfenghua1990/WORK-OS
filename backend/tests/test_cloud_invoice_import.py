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


def test_reject_mismatch_and_red():
    h, lines = sample()
    lines[0]["税额"] = "12.00"
    with pytest.raises(AppError):
        normalize(1, "input", 58, "12345678", h, lines)
    h, lines = sample()
    h["发票状态"] = "已红冲"
    with pytest.raises(AppError):
        normalize(1, "input", 58, "12345678", h, lines)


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
