import asyncio
from importlib import import_module
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import UploadFile

from app.core.errors import AppError
router = import_module("app.modules.evidence.router")


def test_evidence_upload_limit(monkeypatch):
    monkeypatch.setattr(router, "get_settings", lambda: SimpleNamespace(evidence_max_upload_bytes=1024))
    assert asyncio.run(router.read_evidence_upload(UploadFile(BytesIO(b"x" * 1024)))) == b"x" * 1024
    with pytest.raises(AppError):
        asyncio.run(router.read_evidence_upload(UploadFile(BytesIO(b"x" * 1025))))
