from types import SimpleNamespace

import pytest
from app.core.errors import AppError
from app.modules.tax_integration import lemon_read


def test_subjects_return_only_business_fields(monkeypatch):
    calls=[]
    monkeypatch.setattr(lemon_read, "_account", lambda entity: calls.append(entity.id))
    monkeypatch.setattr(lemon_read, "_query", lambda *args: {"数据列表": [
        {"科目编码":"1001","科目名称":"现金","余额方向":"借","内部敏感字段":"hidden"}
    ]})
    rows=lemon_read.read_subjects(SimpleNamespace(id=7))
    assert rows[0]["code"]=="1001"
    assert rows[0]["name"]=="现金"
    assert "内部敏感字段" not in rows[0]
    assert calls==[7,7]


def test_duplicate_subject_codes_fail_closed(monkeypatch):
    monkeypatch.setattr(lemon_read, "_account", lambda entity: None)
    monkeypatch.setattr(lemon_read, "_query", lambda *args: {"数据列表": [
        {"科目编码":"1001","科目名称":"现金"},
        {"科目编码":"1001","科目名称":"重复"}
    ]})
    with pytest.raises(AppError) as exc:
        lemon_read.read_subjects(SimpleNamespace(id=7))
    assert exc.value.code=="LEMON_SUBJECT_INVALID"



def test_subject_mapping_requires_explicit_confirmation(monkeypatch):
    from unittest.mock import Mock
    from app.modules.tax_integration.router import SubjectMappingIn, save_subject_mapping
    db=Mock()
    payload=SubjectMappingIn(entity_id=1,cloud_code="1001",cloud_name="现金",
                             account_id=2,account_code="1001",account_name="现金",account_side="debit",account_category="asset",confirmed=False)
    with pytest.raises(AppError) as exc:
        save_subject_mapping(payload,db,SimpleNamespace(id=1))
    assert exc.value.code=="CONFIRM_REQUIRED"
    db.get.assert_not_called()


def test_changed_cloud_subject_is_rejected(monkeypatch):
    from unittest.mock import Mock
    from app.modules.tax_integration import router
    monkeypatch.setattr(router, "entity_check", lambda db, entity_id: SimpleNamespace(id=entity_id))
    monkeypatch.setattr(router.lemon_read, "read_subjects", lambda entity: [
        {"code":"1001","name":"新名称"}])
    payload=router.SubjectMappingIn(entity_id=1,cloud_code="1001",cloud_name="旧名称",
                                   account_id=2,account_code="1001",account_name="现金",account_side="debit",account_category="asset",confirmed=True)
    with pytest.raises(AppError) as exc:
        router.save_subject_mapping(payload,Mock(),SimpleNamespace(id=1))
    assert exc.value.code=="SUBJECT_CHANGED"
