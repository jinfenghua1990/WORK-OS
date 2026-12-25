from contextlib import nullcontext
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import app.main
from app.modules.treasury import invoice_queue as queue
from app.core import config
from app.core.errors import AppError
from app.modules.treasury.router import submit_invoice_files, invoice_import_service


@pytest.mark.parametrize("direction", ["input", "output"])
def test_production_upload_uses_preview_and_confirm(monkeypatch, direction):
    monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(app_env="production"))
    preview = Mock(return_value={"errors": [], "status": "preview", "batch_id": 11})
    confirm = Mock(return_value={"created":1,"duplicates":0})
    monkeypatch.setattr(invoice_import_service, "preview_upload", preview)
    monkeypatch.setattr(invoice_import_service, "confirm", confirm)
    storage = SimpleNamespace(backend_name="r2")
    upload = SimpleNamespace(filename="test.xlsx", file=BytesIO(b"mock"))
    db, actor = Mock(), SimpleNamespace(id=42)
    db.get.return_value = SimpleNamespace(id=42, username="test", display_name="test", email=None, is_active=True)
    monkeypatch.setattr(queue, "SessionLocal", lambda: nullcontext(db))
    monkeypatch.setattr(queue, "get_user_roles", lambda *_: ["owner"])
    monkeypatch.setattr(queue, "get_storage", lambda: storage)
    monkeypatch.setattr(queue, "engine", SimpleNamespace(begin=lambda: nullcontext(db)))
    insert = Mock(return_value=17)
    monkeypatch.setattr(queue.import_jobs, "enqueue", insert)
    dispatch = Mock()
    monkeypatch.setattr(queue.import_jobs, "dispatch", dispatch)
    assert submit_invoice_files(direction, [upload], 3, storage, actor) == [17]
    insert.assert_called_once_with(db, "invoice", 42, direction, "test.xlsx", b"mock", entity=3)
    dispatch.assert_called_once_with("invoice", queue.process, [17], queue.wake)
    preview.assert_not_called()
    queue.process(dict(uid=42, direction=direction, entity=3, data=b"mock", name="test.xlsx"))
    worker_actor = preview.call_args.args[-1]
    assert worker_actor.id == actor.id
    assert preview.call_args.args[-3:-1] == (3, direction)
    confirm.assert_called_once_with(db, storage, 11, worker_actor)
    with pytest.raises(AppError):
        submit_invoice_files(direction, [], 3, storage, actor)
    assert confirm.call_count == 1
