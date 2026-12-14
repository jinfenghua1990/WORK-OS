from unittest.mock import Mock

from fastapi.testclient import TestClient

from app.core.architecture import probe, PROJECTS
from app.main import create_app
from app.modules.foundation.deps import get_current_user


def test_owner_boundary_and_wrong_project(monkeypatch):
    monkeypatch.setenv("ORIGINALS_DATABASE_URL", "postgresql://user:private@db." + PROJECTS["business"] + ".supabase.co/postgres")
    app = create_app()
    with TestClient(app) as client:
        path = "/api/v1/system/architecture"
        app.dependency_overrides[get_current_user] = lambda: Mock(roles={"viewer"})
        assert client.get(path).status_code == 403
        app.dependency_overrides[get_current_user] = lambda: Mock(roles={"owner"})
        res = client.get(path)
        assert res.json()["originals"]["status"] == "项目不匹配"
        assert "private" not in res.text


def test_capacity_and_redaction(monkeypatch):
    monkeypatch.setenv("R2_LIMIT_BYTES", "100")
    assert probe("r2", lambda: {"bytes": 80})["status"] == "规划扩容"
    assert "percent" not in probe("r2", lambda: {})
    assert "secret" not in str(probe("r2", Mock(side_effect=Exception("secret"))))

