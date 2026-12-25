from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.orm import Session

from app.core.cache import invalidate as invalidate_cache
from app.core.errors import AppError
from app.core.login_limits import LoginAttemptLimiter
from app.core.precision import quantize_tax_rate
from app.core.security import generate_session_token, hash_password, hash_session_token, session_expiry, verify_password
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import (
    AuditLog,
    BusinessLine,
    Currency,
    Entity,
    Party,
    Role,
    TaxRate,
    Uom,
    User,
    UserRole,
    UserSession,
    UserTablePreference,
)
from app.modules.foundation.schemas import (
    BusinessLineCreateRequest,
    CurrencyCreateRequest,
    EntityCreateRequest,
    PartyCreateRequest,
    TaxRateCreateRequest,
    UomCreateRequest,
    UserCreateRequest,
    PasswordResetRequest,
    UserUpdateRequest,
)


def _json_safe(obj: Any) -> Any:
    if obj is None:
        return None
    return json.loads(json.dumps(obj, default=_json_default, ensure_ascii=False))


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def normalize_tax_id(tax_id: str | None) -> str | None:
    if not tax_id:
        return None
    cleaned = re.sub(r"[^A-Za-z0-9]", "", tax_id).upper()
    return cleaned or None


def write_audit_log(
    db: Session,
    *,
    actor_user_id: int | None,
    actor_username: str,
    action: str,
    resource_type: str,
    resource_id: str | int,
    before_snapshot: dict[str, Any] | None = None,
    after_snapshot: dict[str, Any] | None = None,
    ip_address: str | None = None,
    flush: bool = True,
) -> AuditLog:
    row = AuditLog(
        actor_user_id=actor_user_id,
        actor_username=actor_username,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id),
        before_snapshot=_json_safe(before_snapshot),
        after_snapshot=_json_safe(after_snapshot),
        ip_address=ip_address,
    )
    db.add(row)
    if flush:
        db.flush()
    return row


def get_user_roles(db: Session, user_id: int) -> list[str]:
    rows = db.execute(
        select(Role.code).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == user_id)
    ).scalars().all()
    return sorted(rows)


def normalize_phone(value: str | None) -> str | None:
    if not value or not value.strip():
        return None
    normalized = re.sub(r"[\s()-]", "", value)
    if not re.fullmatch(r"\+?[0-9]{5,15}", normalized):
        raise AppError("INVALID_PHONE", "请输入有效手机号（可包含国际区号）", status_code=422)
    return normalized


def _login_aliases(username: str, display_name: str, email: str | None, phone: str | None) -> set[str]:
    return {v.strip().lower() for v in (username, display_name, email, phone) if v and v.strip()}


def _alias_match(values: set[str]):
    return or_(*(func.lower(func.btrim(col)).in_(values)
                 for col in (User.username, User.display_name, User.email, User.phone)))


def resolve_login_user(db: Session, identifier: str) -> User | None:
    identifier = identifier.strip()
    if not identifier:
        return None
    # Existing exact usernames remain usable even if old display names overlap.
    exact = db.scalar(select(User).where(User.username == identifier))
    if exact is not None:
        return exact
    aliases = {identifier.lower()}
    try:
        phone = normalize_phone(identifier)
        if phone:
            aliases.add(phone)
    except AppError:
        pass
    matches = db.scalars(select(User).where(_alias_match(aliases)).limit(2)).all()
    return matches[0] if len(matches) == 1 else None


def _validate_login_fields(db: Session, username: str, display_name: str, email: str | None,
                           phone: str | None, existing: User | None = None) -> None:
    if not username.strip() or not display_name.strip():
        raise AppError("INVALID_LOGIN_IDENTIFIER", "用户名和姓名不能为空", status_code=422)
    values = _login_aliases(username, display_name, email, phone)
    if existing is not None:
        # Do not lock out existing users because legacy names/emails are duplicated.
        values -= _login_aliases(existing.username, existing.display_name, existing.email, existing.phone)
    if not values:
        return
    stmt = select(User.id).where(_alias_match(values))
    if existing is not None:
        stmt = stmt.where(User.id != existing.id)
    if db.scalar(stmt.limit(1)) is not None:
        raise AppError("DUPLICATE_LOGIN_IDENTIFIER", "用户名、姓名、手机号或邮箱已被其他账户使用，请使用不重复的登录信息", status_code=409)


def authenticate_user(
    db: Session,
    *,
    username: str,
    password: str,
    ip_address: str | None,
    user_agent: str | None,
    attempts: LoginAttemptLimiter | None = None,
) -> tuple[User, list[str], str]:
    user = resolve_login_user(db, username)
    account_key = f"account:{user.id}" if user is not None else None
    if attempts is not None and account_key and not attempts.allow(account_key):
        raise AppError("LOGIN_THROTTLED", "登录尝试过多，请稍后重试", status_code=429)
    if not user or not user.is_active or not verify_password(password, user.password_hash):
        raise AppError("INVALID_CREDENTIALS", "登录账号或密码错误", status_code=401)

    raw_token, token_hash = generate_session_token()
    sess = UserSession(
        user_id=user.id,
        token_hash=token_hash,
        expires_at=session_expiry(),
        ip_address=ip_address,
        user_agent=(user_agent or "")[:255] or None,
    )
    db.add(sess)
    roles = get_user_roles(db, user.id)
    write_audit_log(
        db,
        actor_user_id=user.id,
        actor_username=user.username,
        action="auth.login",
        resource_type="user_session",
        resource_id=user.username,
        after_snapshot={"roles": roles},
        ip_address=ip_address,
    )
    db.commit()
    if attempts is not None and account_key:
        attempts.reset(account_key)
    return user, roles, raw_token


def logout_session(db: Session, *, raw_token: str | None, actor: CurrentUser | None) -> None:
    if not raw_token:
        return
    token_hash = hash_session_token(raw_token)
    sess = db.execute(select(UserSession).where(UserSession.token_hash == token_hash)).scalar_one_or_none()
    if sess and sess.revoked_at is None:
        sess.revoked_at = datetime.now(timezone.utc)
        if actor:
            write_audit_log(
                db,
                actor_user_id=actor.id,
                actor_username=actor.username,
                action="auth.logout",
                resource_type="user_session",
                resource_id=sess.id,
                ip_address=actor.ip_address,
            )
        db.commit()
    invalidate_cache(f"session:{token_hash}")


def create_user(db: Session, req: UserCreateRequest, actor: CurrentUser) -> tuple[User, list[str]]:
    db.execute(text("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE"))
    phone = normalize_phone(req.phone)
    email = req.email.strip() if req.email and req.email.strip() else None
    _validate_login_fields(db, req.username, req.display_name, email, phone)

    role_rows = db.execute(select(Role).where(Role.code.in_(req.roles))).scalars().all()
    if len(role_rows) != len(set(req.roles)):
        raise AppError("INVALID_ROLE", "包含未定义的 RBAC 角色代码", status_code=400)

    user = User(
        username=req.username.strip(),
        display_name=req.display_name.strip(),
        email=email,
        phone=phone,
        password_hash=hash_password(req.password),
        is_active=True,
    )
    db.add(user)
    db.flush()

    for r in role_rows:
        db.add(UserRole(user_id=user.id, role_id=r.id))

    assigned = sorted(r.code for r in role_rows)
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="user.create",
        resource_type="user",
        resource_id=user.id,
        after_snapshot={"username": user.username, "display_name": user.display_name, "email": user.email, "phone": user.phone, "roles": assigned},
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(user)
    return user, assigned


def update_user(db: Session, user_id: int, req: UserUpdateRequest, actor: CurrentUser) -> tuple[User, list[str]]:
    db.execute(text("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE"))
    user = db.get(User, user_id)
    if not user:
        raise AppError("USER_NOT_FOUND", "账号不存在", status_code=404)
    before = {"username": user.username, "display_name": user.display_name, "email": user.email, "phone": user.phone,
              "is_active": user.is_active, "roles": get_user_roles(db, user_id)}
    # Only fields the caller actually sent may change; an omitted field keeps
    # its stored value instead of being cleared by a schema default.
    sent = req.model_fields_set
    phone = normalize_phone(req.phone) if "phone" in sent else user.phone
    if "email" in sent:
        email = req.email.strip() if req.email and req.email.strip() else None
    else:
        email = user.email
    is_active = req.is_active if "is_active" in sent else user.is_active
    # A changed username may not claim a different account's exact username,
    # even when that value already appeared as one of this account's old aliases.
    if req.username.strip() != user.username and db.scalar(select(User.id).where(User.username == req.username.strip(), User.id != user_id)) is not None:
        raise AppError("DUPLICATE_LOGIN_IDENTIFIER", "用户名已被占用", status_code=409)
    _validate_login_fields(db, req.username, req.display_name, email, phone, user)
    role_rows = db.execute(select(Role).where(Role.code.in_(req.roles))).scalars().all()
    if len(role_rows) != len(set(req.roles)):
        raise AppError("INVALID_ROLE", "包含未定义的 RBAC 角色代码", status_code=400)
    if actor.id == user_id and (not is_active or "owner" not in req.roles):
        raise AppError("SELF_LOCKOUT", "不能停用自己或移除自己的所有者角色", status_code=400)

    user.username = req.username.strip()
    user.display_name = req.display_name.strip()
    user.email = email
    user.phone = phone
    user.is_active = is_active
    db.execute(delete(UserRole).where(UserRole.user_id == user_id))
    db.flush()
    for r in role_rows:
        db.add(UserRole(user_id=user_id, role_id=r.id))
    assigned = sorted(r.code for r in role_rows)
    if not is_active:
        db.execute(update(UserSession).where(UserSession.user_id == user_id,
                                             UserSession.revoked_at.is_(None)).values(revoked_at=datetime.now(timezone.utc)))
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="user.update",
        resource_type="user",
        resource_id=user_id,
        before_snapshot=before,
        after_snapshot={"username": user.username, "display_name": user.display_name,
                        "email": user.email, "phone": user.phone, "is_active": user.is_active, "roles": assigned},
        ip_address=actor.ip_address,
    )
    db.commit()
    invalidate_cache("session:")
    db.refresh(user)
    return user, assigned


def delete_user(db: Session, user_id: int, actor: CurrentUser) -> None:
    """删除具名账号。仅允许删除没有业务留痕的账号；有留痕的请改用停用。"""
    user = db.get(User, user_id)
    if not user:
        raise AppError("USER_NOT_FOUND", "账号不存在", status_code=404)
    if actor.id == user_id:
        raise AppError("SELF_DELETE", "不能删除当前登录账号", status_code=400)
    roles = get_user_roles(db, user_id)
    if "owner" in roles:
        owner_count = db.execute(
            select(func.count())
            .select_from(UserRole)
            .join(Role, Role.id == UserRole.role_id)
            .where(Role.code == "owner")
        ).scalar_one()
        if owner_count <= 1:
            raise AppError("LAST_OWNER", "不能删除最后一个所有者账号", status_code=400)

    # 除级联表（角色/会话/表格偏好）外，任何对用户的引用都阻止硬删除。
    fks = db.execute(text("""
        SELECT tc.table_name, kcu.column_name, rc.delete_rule
        FROM information_schema.referential_constraints rc
        JOIN information_schema.key_column_usage kcu
          ON kcu.constraint_catalog=rc.constraint_catalog
         AND kcu.constraint_schema=rc.constraint_schema
         AND kcu.constraint_name=rc.constraint_name
        JOIN information_schema.constraint_column_usage ccu
          ON ccu.constraint_catalog=rc.constraint_catalog
         AND ccu.constraint_schema=rc.constraint_schema
         AND ccu.constraint_name=rc.constraint_name
        JOIN information_schema.table_constraints tc
          ON tc.constraint_catalog=rc.constraint_catalog
         AND tc.constraint_schema=rc.constraint_schema
         AND tc.constraint_name=rc.constraint_name
        WHERE ccu.table_name='users' AND tc.table_schema='public'
    """)).all()
    blockers: list[str] = []
    for table, column, rule in fks:
        # 权限授权属于配置项，删除账号时随账号一并清理，不作为业务留痕阻止删除。
        if rule == "CASCADE" or table == "biz_line_memberships":
            continue
        n = db.execute(
            text(f'SELECT count(*) FROM "{table}" WHERE "{column}" = :uid'), {"uid": user_id}
        ).scalar_one()
        if n:
            blockers.append(f"{table} {n}条")
    if blockers:
        raise AppError(
            "USER_IN_USE",
            f"账号已产生业务数据或审计留痕（{'、'.join(blockers[:4])}），不能删除；如需停用请在编辑中改为「停用」",
            status_code=409,
        )

    before = {"username": user.username, "display_name": user.display_name,
              "email": user.email, "is_active": user.is_active, "roles": roles}
    db.execute(delete(UserRole).where(UserRole.user_id == user_id))
    db.execute(delete(UserSession).where(UserSession.user_id == user_id))
    db.execute(delete(UserTablePreference).where(UserTablePreference.user_id == user_id))
    db.execute(text("DELETE FROM biz_line_memberships WHERE user_id = :uid"), {"uid": user_id})
    db.delete(user)
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="user.delete",
        resource_type="user",
        resource_id=user_id,
        before_snapshot=before,
        ip_address=actor.ip_address,
    )
    db.commit()
    invalidate_cache("session:", "scopes:", f"foundation:table_pref:{user_id}:")


def reset_password(db: Session, user_id: int, req: PasswordResetRequest, actor: CurrentUser) -> User:
    user = db.get(User, user_id)
    if not user:
        raise AppError("USER_NOT_FOUND", "账号不存在", status_code=404)
    user.password_hash = hash_password(req.password)
    db.execute(update(UserSession).where(UserSession.user_id == user_id,
                                         UserSession.revoked_at.is_(None)).values(revoked_at=datetime.now(timezone.utc)))
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="user.password_reset",
        resource_type="user",
        resource_id=user_id,
        after_snapshot={"username": user.username, "reason": req.reason},
        ip_address=actor.ip_address,
    )
    db.commit()
    invalidate_cache("session:")
    db.refresh(user)
    return user


def create_entity(db: Session, req: EntityCreateRequest, actor: CurrentUser) -> Entity:
    normalized_tax_id = normalize_tax_id(req.tax_id)
    entity_code = (req.code or normalized_tax_id or "").strip().upper()
    if len(entity_code) < 2 or len(entity_code) > 32:
        raise AppError("INVALID_ENTITY_TAX_ID", "请提供有效的纳税人识别号（2-32位）", status_code=400)
    if db.execute(select(Entity).where(Entity.code == entity_code)).scalar_one_or_none():
        raise AppError("DUPLICATE_ENTITY", f"税号/主体标识 {entity_code} 已存在", status_code=409)
    if normalized_tax_id:
        duplicate_tax = db.execute(select(Entity).where(Entity.tax_id == normalized_tax_id)).scalar_one_or_none()
        if duplicate_tax:
            raise AppError("DUPLICATE_ENTITY_TAX_ID", f"税号 {normalized_tax_id} 已登记为「{duplicate_tax.name}」", status_code=409)
    if req.base_currency != "CNY":
        raise AppError("CNY_REQUIRED", "仅支持人民币", status_code=400)
    if not db.execute(select(Currency).where(Currency.code == req.base_currency)).scalar_one_or_none():
        raise AppError("INVALID_CURRENCY", f"币种 {req.base_currency} 不存在", status_code=400)

    entity = Entity(
        code=entity_code,
        name=req.name.strip(),
        tax_id=normalized_tax_id,
        taxpayer_type=req.taxpayer_type,
        base_currency=req.base_currency,
        created_by=actor.id,
    )
    db.add(entity)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="entity.create",
        resource_type="entity",
        resource_id=entity.id,
        after_snapshot={"code": entity.code, "name": entity.name, "taxpayer_type": entity.taxpayer_type},
        ip_address=actor.ip_address,
    )
    db.commit()
    invalidate_cache("foundation:entities", "scopes:")
    db.refresh(entity)
    return entity


def create_business_line(db: Session, req: BusinessLineCreateRequest, actor: CurrentUser) -> BusinessLine:
    if db.execute(select(BusinessLine).where(BusinessLine.code == req.code)).scalar_one_or_none():
        raise AppError("DUPLICATE_BUSINESS_LINE", f"业务线编码 {req.code} 已存在", status_code=409)
    row = BusinessLine(code=req.code, name=req.name.strip(), created_by=actor.id)
    db.add(row)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="business_line.create",
        resource_type="business_line",
        resource_id=row.id,
        after_snapshot={"code": row.code, "name": row.name},
        ip_address=actor.ip_address,
    )
    db.commit()
    invalidate_cache("foundation:business_lines", "scopes:")
    db.refresh(row)
    return row


def create_party(db: Session, req: PartyCreateRequest, actor: CurrentUser, *, commit: bool = True) -> Party:
    if db.execute(select(Party).where(Party.code == req.code)).scalar_one_or_none():
        raise AppError("DUPLICATE_PARTY", f"往来单位编码 {req.code} 已存在", status_code=409)
    if req.entity_id is not None:
        if not db.execute(select(Entity).where(Entity.id == req.entity_id)).scalar_one_or_none():
            raise AppError("ENTITY_NOT_FOUND", f"主体 ID {req.entity_id} 不存在", status_code=404)
    normalized_tax_id = normalize_tax_id(req.tax_id)
    if normalized_tax_id:
        duplicate_tax_id = db.execute(
            select(Party).where(
                Party.normalized_tax_id == normalized_tax_id,
                or_(Party.entity_id == req.entity_id, Party.entity_id.is_(None)),
            ).limit(1)
        ).scalar_one_or_none()
        if duplicate_tax_id:
            raise AppError("DUPLICATE_PARTY_TAX_ID", f"该税号已登记为「{duplicate_tax_id.name}」", status_code=409)
    if req.default_currency != "CNY":
        raise AppError("CNY_REQUIRED", "仅支持人民币", status_code=400)
    if not db.execute(select(Currency).where(Currency.code == req.default_currency)).scalar_one_or_none():
        raise AppError("INVALID_CURRENCY", f"币种 {req.default_currency} 不存在", status_code=400)

    row = Party(
        entity_id=req.entity_id,
        code=req.code,
        name=req.name.strip(),
        party_roles=list(dict.fromkeys(req.party_roles)),
        tax_id=req.tax_id.strip() if req.tax_id else None,
        normalized_tax_id=normalized_tax_id,
        default_currency=req.default_currency,
        created_by=actor.id,
    )
    db.add(row)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="party.create",
        resource_type="party",
        resource_id=row.id,
        after_snapshot={"code": row.code, "name": row.name, "roles": row.party_roles, "tax_id": row.normalized_tax_id},
        ip_address=actor.ip_address,
    )
    if commit:
        db.commit()
        db.refresh(row)
        invalidate_cache("foundation:parties")
    return row


def create_currency(db: Session, req: CurrencyCreateRequest, actor: CurrentUser) -> Currency:
    if db.execute(select(Currency).where(Currency.code == req.code)).scalar_one_or_none():
        raise AppError("DUPLICATE_CURRENCY", f"币种 {req.code} 已存在", status_code=409)
    row = Currency(code=req.code, name=req.name.strip(), symbol=req.symbol.strip(), minor_unit=req.minor_unit)
    db.add(row)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="currency.create",
        resource_type="currency",
        resource_id=row.code,
        after_snapshot={"code": row.code, "minor_unit": row.minor_unit},
        ip_address=actor.ip_address,
    )
    db.commit()
    invalidate_cache("treasury:currency_map", "foundation:currencies")
    db.refresh(row)
    return row


def create_uom(db: Session, req: UomCreateRequest, actor: CurrentUser) -> Uom:
    if db.execute(select(Uom).where(Uom.code == req.code)).scalar_one_or_none():
        raise AppError("DUPLICATE_UOM", f"计量单位 {req.code} 已存在", status_code=409)
    row = Uom(code=req.code, name=req.name.strip(), category=req.category.strip(), decimal_places=req.decimal_places)
    db.add(row)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="uom.create",
        resource_type="uom",
        resource_id=row.code,
        after_snapshot={"code": row.code, "decimal_places": row.decimal_places},
        ip_address=actor.ip_address,
    )
    db.commit()
    invalidate_cache("foundation:uoms", "coffee:uom_decimals")
    db.refresh(row)
    return row


def create_tax_rate(db: Session, req: TaxRateCreateRequest, actor: CurrentUser) -> TaxRate:
    if db.execute(select(TaxRate).where(TaxRate.code == req.code)).scalar_one_or_none():
        raise AppError("DUPLICATE_TAX_RATE", f"税率编码 {req.code} 已存在", status_code=409)
    dec_rate = quantize_tax_rate(req.rate, field_name="rate")
    row = TaxRate(
        code=req.code,
        name=req.name.strip(),
        rate=dec_rate,
        tax_basis=req.tax_basis.strip(),
        effective_from=req.effective_from,
        effective_to=req.effective_to,
        created_by=actor.id,
    )
    db.add(row)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="tax_rate.create",
        resource_type="tax_rate",
        resource_id=row.id,
        after_snapshot={"code": row.code, "rate": str(dec_rate), "effective_from": str(row.effective_from)},
        ip_address=actor.ip_address,
    )
    db.commit()
    invalidate_cache("foundation:tax_rates")
    db.refresh(row)
    return row
