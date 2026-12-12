from uuid import uuid4
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.errors import AppError
from app.core.login_limits import LoginAttemptLimiter
from app.core.security import hash_password
from app.modules.foundation import service
from app.modules.foundation.models import User, Role
from app.modules.foundation.schemas import UserCreateRequest, UserUpdateRequest


def test_login_identifiers_and_collisions():
    suffix = uuid4().hex[:12]
    password = "test-password-123"
    with SessionLocal() as db:
        role = db.scalar(select(Role.code).limit(1))
        actor = SimpleNamespace(id=None, username="test-actor", ip_address=None)
        name = "测试姓名" + suffix
        username = "login-" + suffix
        email = suffix + "@example.test"
        phone = "+86" + str(int(suffix, 16) % 10**11).zfill(11)
        user, roles = service.create_user(db, UserCreateRequest(
            username=username, display_name=name, email=email, phone=phone,
            password=password, roles=[role]), actor)
        for identifier in (username, name, email.upper(), phone, phone[:3] + " " + phone[3:]):
            logged_in, got_roles, token = service.authenticate_user(
                db, username=identifier, password=password, ip_address=None, user_agent=None)
            assert logged_in.id == user.id and got_roles == roles and token
        with pytest.raises(AppError) as duplicate:
            service.create_user(db, UserCreateRequest(
                username="other-" + suffix, display_name="其他" + suffix,
                email=email.upper(), password=password, roles=[role]), actor)
        assert duplicate.value.status_code == 409
        db.rollback()
        attempts = LoginAttemptLimiter(limit=2)
        for identifier in (username, email):
            with pytest.raises(AppError) as invalid:
                service.authenticate_user(db, username=identifier, password="bad-password",
                    ip_address=None, user_agent=None, attempts=attempts)
            assert invalid.value.status_code == 401
        with pytest.raises(AppError) as throttled:
            service.authenticate_user(db, username=phone, password=password,
                ip_address=None, user_agent=None, attempts=attempts)
        assert throttled.value.status_code == 429
        legacy = User(username="legacy-" + suffix, display_name=name,
                      password_hash=hash_password(password), is_active=True)
        db.add(legacy)
        db.commit()
        assert service.resolve_login_user(db, name) is None
        assert service.resolve_login_user(db, username).id == user.id
        assert service.resolve_login_user(db, legacy.username).id == legacy.id
        service.update_user(db, user.id, UserUpdateRequest(
            username=username, display_name=name, email=email, roles=[role], is_active=False), actor)
        assert db.get(User, user.id).phone == phone
        with pytest.raises(AppError) as disabled:
            service.authenticate_user(db, username=phone, password=password, ip_address=None, user_agent=None)
        assert disabled.value.status_code == 401
