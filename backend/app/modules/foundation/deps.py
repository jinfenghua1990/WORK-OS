from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import AppError
from app.core.security import SESSION_COOKIE_NAME, hash_session_token
from app.modules.foundation.models import Role, User, UserRole, UserSession


@dataclass(frozen=True)
class CurrentUser:
    id: int
    username: str
    display_name: str
    email: str | None
    roles: frozenset[str]
    ip_address: str | None


def get_client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return request.client.host if request.client else None


def get_current_user(request: Request, db: Session = Depends(get_db)) -> CurrentUser:
    raw_token = request.cookies.get(SESSION_COOKIE_NAME)
    if not raw_token:
        raise AppError("UNAUTHORIZED", "请先登录后再访问此接口", status_code=401)

    token_hash = hash_session_token(raw_token)
    now = datetime.now(timezone.utc)
    session_row = db.execute(
        select(UserSession).where(
            UserSession.token_hash == token_hash,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
        )
    ).scalar_one_or_none()
    if not session_row:
        raise AppError("UNAUTHORIZED", "会话已失效或已退出，请重新登录", status_code=401)

    user = db.execute(select(User).where(User.id == session_row.user_id)).scalar_one_or_none()
    if not user or not user.is_active:
        raise AppError("UNAUTHORIZED", "账号不可用或已被停用", status_code=401)

    role_codes = db.execute(
        select(Role.code)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user.id)
    ).scalars().all()

    return CurrentUser(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        email=user.email,
        roles=frozenset(role_codes),
        ip_address=get_client_ip(request),
    )


def require_roles(*allowed_roles: str) -> Callable[[CurrentUser], CurrentUser]:
    allowed = frozenset(allowed_roles)

    def _checker(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not current_user.roles.intersection(allowed):
            raise AppError(
                "FORBIDDEN",
                f"权限不足：当前角色 {sorted(current_user.roles)} 无权执行该操作（需 {sorted(allowed)} 之一）",
                status_code=403,
            )
        return current_user

    return _checker
