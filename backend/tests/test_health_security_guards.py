from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.core.errors import AppError
from app.main import create_app
from app.modules.coffee import finance_recon_service
from app.modules.foundation.deps import CurrentUser, get_current_user
from app.modules.treasury import invoice_queue


def test_finance_reconciliation_refresh_blocks_non_finance_roles():
    viewer = SimpleNamespace(id=99, roles={"viewer"})
    source = SimpleNamespace(id=1)
    with pytest.raises(AppError) as exc_info:
        finance_recon_service.build_reconciliation_detail(
            db=None,  # type: ignore[arg-type]
            source=source,  # type: ignore[arg-type]
            actor=viewer,  # type: ignore[arg-type]
            auto_refresh=True,
        )
    assert exc_info.value.status_code == 403
    assert exc_info.value.code == "FORBIDDEN"


def test_sensitive_endpoints_reject_ops_clerk():
    app = create_app()
    app.dependency_overrides[get_db] = lambda: Mock()
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        id=42,
        username="ops",
        email="ops@example.com",
        display_name="Ops Clerk",
        roles={"ops_clerk"},
        ip_address="127.0.0.1",
    )
    with TestClient(app) as client:
        assert client.get("/api/v1/foundation/audit-logs").status_code == 403
        assert client.get("/api/v1/system/monitor").status_code == 403
        assert client.get("/api/v1/treasury/bank-accounts").status_code == 403
        assert client.get("/api/v1/treasury/bank-transactions").status_code == 403
        assert client.get("/api/v1/treasury/expenses").status_code == 403
        assert client.get("/api/v1/treasury/personal-advances").status_code == 403
        assert client.get("/api/v1/ledger/journals").status_code == 403
        assert client.get("/api/v1/ledger/trial-balance", params={"entity_id": 1}).status_code == 403
        assert client.put(
            "/api/v1/accountant-pack/mail-config",
            json={"smtp_host": "smtp.example.com", "smtp_port": 465, "smtp_username": "a@example.com"},
        ).status_code == 403


def test_accountant_pack_ssrf_and_email_guards():
    from app.modules.accountant_pack import service as ap_service

    for bad_host in ("127.0.0.1", "169.254.169.254", "10.0.0.1", "localhost", "svc.internal"):
        with pytest.raises(AppError) as exc_info:
            ap_service._validate_smtp_host(bad_host)
        assert exc_info.value.code == "SMTP_HOST_BLOCKED"

    for bad_email in ("a@b.com\r\nBcc:evil@x.com", "not-an-email", ""):
        with pytest.raises(AppError) as exc_info:
            ap_service._validate_email_addr(bad_email)
        assert exc_info.value.code == "INVALID_EMAIL_ADDRESS"

    assert ap_service._safe_excel_cell("=CMD|'/C calc'!A0") == "'=CMD|'/C calc'!A0"
    assert ap_service._safe_excel_cell("+SUM(A1:A2)") == "'+SUM(A1:A2)"
    assert ap_service._safe_excel_cell("normal text") == "normal text"


def test_monitor_default_health_has_no_cx23():
    from app.ops import monitor

    assert "cx23" not in monitor.DEFAULT_HEALTH.lower()
    assert "work-os.alsvidbike.com" in monitor.DEFAULT_HEALTH


def test_local_storage_put_bytes_atomic(tmp_path):
    from app.core.storage import LocalStorageBackend

    backend = LocalStorageBackend(tmp_path)
    stored = backend.put_bytes(b"hello-work-os")
    assert not stored.deduplicated
    assert backend.get_bytes(stored.object_key) == b"hello-work-os"
    assert list(tmp_path.rglob("*.tmp")) == []


def test_invoice_queue_enqueue_caps_batch_size():
    with pytest.raises(AppError) as exc_info:
        invoice_queue.enqueue([object()] * 51, uid=1, direction="input", entity=1)
    assert exc_info.value.status_code == 422
    assert exc_info.value.code == "INVALID_FILE_COUNT"
