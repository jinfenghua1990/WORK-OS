from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from ipaddress import ip_address

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.cache import get_or_set
from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import AppError
from app.core.runtime import cloud_run_runtime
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


def _parse_hop(hop: str):
    """Parse one X-Forwarded-For element, tolerating brackets and ports."""
    value = hop.strip()
    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            return None
        value = value[1:end]
    elif value.count(":") == 1 and "." in value:
        value = value.split(":", 1)[0]
    try:
        return ip_address(value)
    except ValueError:
        return None


def get_client_ip(request: Request) -> str | None:
    """Return the address the trusted edge attributes to the caller.

    Google's edge appends two entries to ``X-Forwarded-For``: the client address
    it observed, then its own forwarding-rule address. Everything before that
    pair was supplied by the caller and is explicitly not validated, so the
    attributable address is the entry just before the edge's own hops — not the
    last one, which is the load balancer and would collapse every caller onto a
    single audit record and throttle bucket.

    The header is only honoured behind the managed edge. On a direct local
    install any client could otherwise invent its own address and bypass the
    per-source login throttle, so the transport peer is used there instead.
    """
    settings = get_settings()
    trusted = settings.trust_forwarded_for
    if trusted is None:
        trusted = cloud_run_runtime()
    if trusted:
        cf_ip = request.headers.get("cf-connecting-ip")
        if cf_ip:
            parsed_cf = _parse_hop(cf_ip)
            if parsed_cf is not None:
                return str(parsed_cf)[:64]
    forwarded = request.headers.get("x-forwarded-for") if trusted else None
    if forwarded:
        hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
        index = len(hops) - 1 - settings.trusted_edge_hops
        if 0 <= index < len(hops):
            address = _parse_hop(hops[index])
            if address is not None:
                return str(address)[:64]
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
        roles = sorted(row.code for row in rows if row.code is not None)
        return UserOut(
            id=user.id,
            username=user.username,
            display_name=user.display_name,
            email=user.email,
            phone=user.phone,
            is_active=user.is_active,
            created_at=user.created_at,
            roles=roles,
            solo_owner_mode=get_settings().owner_self_approval_enabled and ("owner" in roles),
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
