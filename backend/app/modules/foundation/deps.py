from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.cache import get_or_set
from app.core.database import get_db
from app.core.errors import AppError
from app.core.security import session_cookie_name, hash_session_token
from app.modules.foundation.models import Role, User, UserRole, UserSession
from app.modules.foundation.schemas import UserOut

# A short-lived per-process cache avoids one remote DB round trip on every API
# call. Writes that revoke sessions, change roles or disable users invalidate
# the relevant keys immediately; other workers see the change within the TTL.
# The cache is single-flight (see app.core.cache.get_or_set), so a burst of
# requests after expiry performs one validation instead of one per request.
# Keep the TTL short: it is also the worst-case delay before a revoked session
# or a removed role takes effect on another instance.
SESSION_PROFILE_TTL_SECONDS = 15.0


@dataclass(frozen=True)
class CurrentUser:
    id: int
    username: str
    display_name: str
    email: str | None
    roles: frozenset[str]
    ip_address: str | None


def get_client_ip(request: Request) -> str | None:
    """Return the address observed by the trusted edge.

    Google Cloud Run appends the real client address to ``X-Forwarded-For``,
    so any earlier hop was supplied by the caller and may be forged. Only the
    last hop is used for audit records and throttling.
    """
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
        if hops:
            return hops[-1][:64]
    return request.client.host if request.client else None


def get_session_profile(request: Request, db: Session = Depends(get_db)) -> UserOut:
    """Resolve the active session and all roles in a single database round trip."""
    raw_token = request.cookies.get(session_cookie_name(request))
    if not raw_token:
        raise AppError("UNAUTHORIZED", "请先登录后再访问此接口", status_code=401)

    token_hash = hash_session_token(raw_token)

    def load_profile() -> UserOut:
        rows = db.execute(
            select(User.id, User.username, User.display_name, User.email, User.phone, User.is_active, User.created_at, Role.code)
            .select_from(UserSession)
            .join(User, User.id == UserSession.user_id)
            .outerjoin(UserRole, UserRole.user_id == User.id)
            .outerjoin(Role, Role.id == UserRole.role_id)
            .where(
                UserSession.token_hash == token_hash,
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > datetime.now(timezone.utc),
            )
        ).all()
        if not rows:
            raise AppError("UNAUTHORIZED", "会话已失效或已退出，请重新登录", status_code=401)
        user = rows[0]
        if not user.is_active:
            raise AppError("UNAUTHORIZED", "账号不可用或已被停用", status_code=401)
        return UserOut(
            id=user.id,
            username=user.username,
            display_name=user.display_name,
            email=user.email,
            phone=user.phone,
            is_active=user.is_active,
            created_at=user.created_at,
            roles=sorted(row.code for row in rows if row.code is not None),
        )

    return get_or_set(f"session:{token_hash}", SESSION_PROFILE_TTL_SECONDS, load_profile)


def get_current_user(request: Request, db: Session = Depends(get_db)) -> CurrentUser:
    user = get_session_profile(request, db)
    return CurrentUser(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        email=user.email,
        roles=frozenset(user.roles),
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
