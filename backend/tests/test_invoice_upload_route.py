from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import app.main
from app.core import config
from app.core.errors import AppError
from app.modules.treasury.router import submit_invoice_files, invoice_import_service


@pytest.mark.parametrize("direction", ["input", "output"])
def test_production_upload_uses_preview_and_confirm(monkeypatch, direction):
    monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(app_env="production"))
    preview = Mock(return_value={"errors": [], "status": "preview", "batch_id": 11})
    confirm = Mock()
    monkeypatch.setattr(invoice_import_service, "preview_upload", preview)
    monkeypatch.setattr(invoice_import_service, "confirm", confirm)
    storage = SimpleNamespace(backend_name="r2")
    upload = SimpleNamespace(filename="test.xlsx", file=BytesIO(b"mock"))
    db, actor = Mock(), Mock()
    assert submit_invoice_files(direction,[upload],3,db,storage,actor)==[1]
    assert preview.call_args.args[-3:]==(3,direction,actor)
    confirm.assert_called_once_with(db,storage,11,actor)
    with pytest.raises(AppError):
        submit_invoice_files(direction,[],3,db,storage,actor)
    assert confirm.call_count==1
