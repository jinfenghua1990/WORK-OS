from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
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
)
from app.modules.foundation.schemas import (
    BusinessLineCreateRequest,
    CurrencyCreateRequest,
    EntityCreateRequest,
    PartyCreateRequest,
    TaxRateCreateRequest,
    UomCreateRequest,
    UserCreateRequest,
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
    db.flush()
    return row


def get_user_roles(db: Session, user_id: int) -> list[str]:
    rows = db.execute(
        select(Role.code).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == user_id)
    ).scalars().all()
    return sorted(rows)


def authenticate_user(
    db: Session,
    *,
    username: str,
    password: str,
    ip_address: str | None,
    user_agent: str | None,
) -> tuple[User, list[str], str]:
    user = db.execute(select(User).where(User.username == username.strip())).scalar_one_or_none()
    if not user or not user.is_active or not verify_password(password, user.password_hash):
        raise AppError("INVALID_CREDENTIALS", "用户名或密码错误", status_code=401)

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


def create_user(db: Session, req: UserCreateRequest, actor: CurrentUser) -> tuple[User, list[str]]:
    exists = db.execute(select(User).where(User.username == req.username.strip())).scalar_one_or_none()
    if exists:
        raise AppError("DUPLICATE_USERNAME", f"用户名 {req.username} 已存在", status_code=409)

    role_rows = db.execute(select(Role).where(Role.code.in_(req.roles))).scalars().all()
    if len(role_rows) != len(set(req.roles)):
        raise AppError("INVALID_ROLE", "包含未定义的 RBAC 角色代码", status_code=400)

    user = User(
        username=req.username.strip(),
        display_name=req.display_name.strip(),
        email=req.email,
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
        after_snapshot={"username": user.username, "display_name": user.display_name, "roles": assigned},
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(user)
    return user, assigned


def create_entity(db: Session, req: EntityCreateRequest, actor: CurrentUser) -> Entity:
    if db.execute(select(Entity).where(Entity.code == req.code)).scalar_one_or_none():
        raise AppError("DUPLICATE_ENTITY", f"主体编码 {req.code} 已存在", status_code=409)
    if not db.execute(select(Currency).where(Currency.code == req.base_currency)).scalar_one_or_none():
        raise AppError("INVALID_CURRENCY", f"币种 {req.base_currency} 不存在", status_code=400)

    entity = Entity(
        code=req.code,
        name=req.name.strip(),
        tax_id=normalize_tax_id(req.tax_id),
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
    db.refresh(row)
    return row


def create_party(db: Session, req: PartyCreateRequest, actor: CurrentUser) -> Party:
    if db.execute(select(Party).where(Party.code == req.code)).scalar_one_or_none():
        raise AppError("DUPLICATE_PARTY", f"往来单位编码 {req.code} 已存在", status_code=409)
    if req.entity_id is not None:
        if not db.execute(select(Entity).where(Entity.id == req.entity_id)).scalar_one_or_none():
            raise AppError("ENTITY_NOT_FOUND", f"主体 ID {req.entity_id} 不存在", status_code=404)
    if not db.execute(select(Currency).where(Currency.code == req.default_currency)).scalar_one_or_none():
        raise AppError("INVALID_CURRENCY", f"币种 {req.default_currency} 不存在", status_code=400)

    row = Party(
        entity_id=req.entity_id,
        code=req.code,
        name=req.name.strip(),
        party_roles=list(dict.fromkeys(req.party_roles)),
        tax_id=req.tax_id.strip() if req.tax_id else None,
        normalized_tax_id=normalize_tax_id(req.tax_id),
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
    db.commit()
    db.refresh(row)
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
    db.refresh(row)
    return row
