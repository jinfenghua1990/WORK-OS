from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
import pytest

from app.core.database import get_db
from app.core.login_limits import LoginAttemptLimiter
from app.core.errors import AppError
from app.main import create_app
from app.modules.foundation import service


def test_login_attempts_are_bounded_and_expire(monkeypatch):
    monkeypatch.setattr("app.core.login_limits.monotonic", lambda: 100.0)
    limit = LoginAttemptLimiter(limit=2, window=10, capacity=2)
    assert limit.allow("alice")
    assert limit.allow(" alice ")
    assert not limit.allow("alice")
    assert limit.allow("bob")
    assert not limit.allow("charlie")
    limit.reset("bob")
    assert limit.allow("charlie")
    monkeypatch.setattr("app.core.login_limits.monotonic", lambda: 111.0)
    assert limit.allow("alice")


def test_login_throttle_response(monkeypatch):
    app = create_app()
    app.state.login_attempts = LoginAttemptLimiter(limit=2)
    app.dependency_overrides[get_db] = lambda: Mock()
    authenticate = Mock(side_effect=AppError("INVALID_CREDENTIALS", "invalid", status_code=401))
    monkeypatch.setattr(service, "authenticate_user", authenticate)
    with TestClient(app) as client:
        body = {"username": "alice", "password": "badpassword"}
        assert client.post("/api/v1/foundation/auth/login", json=body).status_code == 401
        assert client.post("/api/v1/foundation/auth/login", json=body).status_code == 401
        assert client.post("/api/v1/foundation/auth/login", json=body).status_code == 429
        assert authenticate.call_count == 2


def test_health_reports_database_failure():
    db = Mock()
    db.execute.side_effect = OperationalError("SELECT 1", {}, Exception("unreachable"))
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        response = client.get("/api/v1/health")
    assert response.status_code == 503
    assert response.json()["db_ok"] is False
    assert response.json()["status"] == "degraded"
    db.rollback.assert_called_once()


def test_spa_unknown_api_is_json_404():
    if not (Path(__file__).resolve().parents[2] / "frontend/dist/index.html").is_file():
        pytest.skip("Run frontend build before checking SPA routing")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: Mock()
    with TestClient(app) as client:
        res = client.get("/api/v1/does-not-exist")
        assert res.status_code == 404
        assert res.json()["code"] == "API_NOT_FOUND"
        page = client.get("/coffee/sales")
        assert page.status_code == 200
        assert page.headers["content-type"].startswith("text/html")
        assert page.headers["cache-control"] == "private, no-store"
