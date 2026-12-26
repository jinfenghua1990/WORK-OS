from types import SimpleNamespace

import pytest

from app.modules.ledger.subject_refresh_worker import local_runtime
from scripts.fetch_lemon_missing_vouchers import normalize_detail


def test_refresh_is_local_only(monkeypatch):
    monkeypatch.delenv('K_SERVICE', raising=False)
    settings = SimpleNamespace(app_env='production', app_host='127.0.0.1', app_port=8086)
    assert local_runtime(settings)
    settings.app_port = 8087
    assert local_runtime(settings)
    settings.app_host = '0.0.0.0'
    assert not local_runtime(settings)
    settings.app_host = '127.0.0.1'
    monkeypatch.setenv('K_SERVICE', 'work-os')
    assert not local_runtime(settings)


def test_cloud_detail_requires_matching_ids_and_balanced_lines():
    detail = {'期间ID':8,'凭证ID':9,'凭证字':'记','凭证号数字':1,'凭证分录':[
        {'科目编码':'5602','科目名称':'管理费用','借方金额':'10','贷方金额':'0'},
        {'科目编码':'1002','借方金额':'0','贷方金额':'10'}]}
    result = normalize_detail(detail,'8','9','2023-09')
    assert result['source_header']['凭证ID'] == '9' and result['lines'][0]['subject_code'] == '5602'
    with pytest.raises(ValueError):
        normalize_detail(detail,'8','10','2023-09')
    detail['凭证分录'][1]['贷方金额'] = '9'
    with pytest.raises(ValueError):
        normalize_detail(detail,'8','9','2023-09')
