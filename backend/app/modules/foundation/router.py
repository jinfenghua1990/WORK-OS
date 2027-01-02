from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.cache import get_or_set, invalidate as invalidate_cache
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.database import get_db
from app.core.security import session_cookie_name
from app.modules.evidence.models import EvidenceFile, ImportBatch
from app.modules.foundation import service
from app.modules.foundation.deps import CurrentUser, get_client_ip, get_current_user, get_session_profile, require_roles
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
    UserTablePreference,
)
from app.modules.foundation.schemas import (
    AuditLogOut,
    BusinessLineCreateRequest,
    BusinessLineOut,
    CurrencyCreateRequest,
    CurrencyOut,
    EntityCreateRequest,
    EntityOut,
    LoginRequest,
    PartyCreateRequest,
    PartyOut,
    PasswordResetRequest,
    RoleOut,
    TaxRateCreateRequest,
    TaxRateOut,
    UomCreateRequest,
    UomOut,
    UserCreateRequest,
    UserOut,
    UserUpdateRequest,
)

router = APIRouter(prefix="/api/v1/foundation", tags=["foundation"])


@router.get("/status")
def foundation_status() -> dict[str, object]:
    return {"module": "foundation", "layer": "L1", "stage": 1, "status": "ready"}


@router.post("/auth/login", response_model=UserOut)
def login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)) -> UserOut:
    attempts = request.app.state.login_attempts
    attempt_key = "identifier:" + payload.username.strip().lower()
    client_ip = get_client_ip(request)
    ip_attempts = getattr(request.app.state, "login_ip_attempts", None)
    ip_key = "ip:" + client_ip if client_ip else None
    # Gate the source without charging it: a shared NAT address must not be
    # locked out by its own successful logins, and one valid credential must
    # not become a way to keep the bucket empty.
    if ip_attempts is not None and ip_key and not ip_attempts.check(ip_key):
        raise AppError("LOGIN_THROTTLED", "登录尝试过多，请稍后重试", status_code=429)
    if not attempts.allow(attempt_key):
        raise AppError("LOGIN_THROTTLED", "登录尝试过多，请稍后重试", status_code=429)
    try:
        user, roles, raw_token = service.authenticate_user(
            db,
            username=payload.username,
            password=payload.password,
            ip_address=client_ip,
            user_agent=request.headers.get("user-agent"),
            attempts=attempts,
        )
    except Exception:
        if ip_attempts is not None and ip_key:
            ip_attempts.allow(ip_key)
        raise
    attempts.reset(attempt_key)
    settings = get_settings()
    forwarded_https = (
        bool(settings.trust_forwarded_for)
        and request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower() == "https"
    )
    response.set_cookie(
        key=session_cookie_name(request),
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=settings.app_env == "production" or forwarded_https,
        path="/",
    )
    return UserOut(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        email=user.email,
        phone=user.phone,
        is_active=user.is_active,
        roles=roles,
        created_at=user.created_at,
        solo_owner_mode=settings.owner_self_approval_enabled and ("owner" in roles),
    )


@router.post("/auth/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> dict[str, str]:
    raw_token = request.cookies.get(session_cookie_name(request))
    actor: CurrentUser | None = None
    try:
        actor = get_current_user(request, db)
    except Exception:
        actor = None
    service.logout_session(db, raw_token=raw_token, actor=actor)
    response.delete_cookie(session_cookie_name(request), path="/")
    return {"status": "logged_out"}


@router.get("/auth/me", response_model=UserOut)
def auth_me(profile: UserOut = Depends(get_session_profile)) -> UserOut:
    return profile


@router.get("/summary")
def foundation_summary(
    _: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    models = {
        "users": User,
        "entities": Entity,
        "business_lines": BusinessLine,
        "parties": Party,
        "evidence_files": EvidenceFile,
        "import_batches": ImportBatch,
        "audit_logs": AuditLog,
    }
    counts = db.execute(select(*(
        select(func.count(model.id)).scalar_subquery().label(name)
        for name, model in models.items()
    ))).mappings().one()
    return dict(counts)


@router.get("/roles", response_model=list[RoleOut])
def list_roles(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> list[RoleOut]:
    rows = db.execute(select(Role).order_by(Role.id)).scalars().all()
    return [RoleOut.model_validate(r) for r in rows]


@router.get("/users", response_model=list[UserOut])
def list_users(actor: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> list[UserOut]:
    rows = db.execute(
        select(User, Role.code)
        .outerjoin(UserRole, UserRole.user_id == User.id)
        .outerjoin(Role, Role.id == UserRole.role_id)
        .order_by(User.id, Role.code)
    ).all()
    users = {}
    for user, role_code in rows:
        _, roles = users.setdefault(user.id, (user, []))
        if role_code is not None:
            roles.append(role_code)
    return [
        UserOut(
            id=u.id,
            username=u.username,
            display_name=u.display_name,
            email=u.email,
            phone=u.phone if "owner" in actor.roles or actor.id == u.id else None,
            is_active=u.is_active,
            roles=sorted(roles),
            created_at=u.created_at,
        )
        for u, roles in users.values()
    ]


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(
    payload: UserCreateRequest,
    actor: CurrentUser = Depends(require_roles("owner")),
    db: Session = Depends(get_db),
) -> UserOut:
    u, roles = service.create_user(db, payload, actor)
    return UserOut(
        id=u.id,
        username=u.username,
        display_name=u.display_name,
        email=u.email,
        phone=u.phone,
        is_active=u.is_active,
        roles=roles,
        created_at=u.created_at,
    )


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: int,
    payload: UserUpdateRequest,
    actor: CurrentUser = Depends(require_roles("owner")),
    db: Session = Depends(get_db),
) -> UserOut:
    u, roles = service.update_user(db, user_id, payload, actor)
    return UserOut(
        id=u.id,
        username=u.username,
        display_name=u.display_name,
        email=u.email,
        phone=u.phone,
        is_active=u.is_active,
        roles=roles,
        created_at=u.created_at,
    )


@router.delete("/users/{user_id}")
def delete_user(
    user_id: int,
    actor: CurrentUser = Depends(require_roles("owner")),
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    service.delete_user(db, user_id, actor)
    return {"ok": True}


@router.post("/users/{user_id}/reset-password", response_model=UserOut)
def reset_user_password(
    user_id: int,
    payload: PasswordResetRequest,
    actor: CurrentUser = Depends(require_roles("owner")),
    db: Session = Depends(get_db),
) -> UserOut:
    u = service.reset_password(db, user_id, payload, actor)
    return UserOut(
        id=u.id,
        username=u.username,
        display_name=u.display_name,
        email=u.email,
        phone=u.phone,
        is_active=u.is_active,
        roles=service.get_user_roles(db, u.id),
        created_at=u.created_at,
    )


@router.get("/audit-logs", response_model=list[AuditLogOut])
def list_audit_logs(
    limit: int = Query(default=50, ge=1, le=200),
    resource_type: str | None = None,
    _: CurrentUser = Depends(require_roles("owner", "auditor", "finance_approver")),
    db: Session = Depends(get_db),
) -> list[AuditLogOut]:
    stmt = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if resource_type:
        stmt = stmt.where(AuditLog.resource_type == resource_type)
    rows = db.execute(stmt).scalars().all()
    return [AuditLogOut.model_validate(r) for r in rows]


# Reference data is read on almost every page and changes rarely.
REFERENCE_CACHE_TTL_SECONDS = 300.0
TABLE_PREFERENCE_CACHE_TTL_SECONDS = 300.0


@router.get("/entities", response_model=list[EntityOut])
def list_entities(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> list[EntityOut]:
    def load() -> list[EntityOut]:
        rows = db.execute(select(Entity).order_by(Entity.id)).scalars().all()
        return [EntityOut.model_validate(r) for r in rows]

    return get_or_set("foundation:entities", REFERENCE_CACHE_TTL_SECONDS, load)


@router.post("/entities", response_model=EntityOut, status_code=201)
def create_entity(
    payload: EntityCreateRequest,
    actor: CurrentUser = Depends(require_roles("owner", "finance_approver")),
    db: Session = Depends(get_db),
) -> EntityOut:
    return EntityOut.model_validate(service.create_entity(db, payload, actor))


@router.get("/business-lines", response_model=list[BusinessLineOut])
def list_business_lines(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> list[BusinessLineOut]:
    def load() -> list[BusinessLineOut]:
        rows = db.execute(select(BusinessLine).order_by(BusinessLine.id)).scalars().all()
        return [BusinessLineOut.model_validate(r) for r in rows]

    return get_or_set("foundation:business_lines", REFERENCE_CACHE_TTL_SECONDS, load)


@router.post("/business-lines", response_model=BusinessLineOut, status_code=201)
def create_business_line(
    payload: BusinessLineCreateRequest,
    actor: CurrentUser = Depends(require_roles("owner", "finance_approver")),
    db: Session = Depends(get_db),
) -> BusinessLineOut:
    return BusinessLineOut.model_validate(service.create_business_line(db, payload, actor))


@router.get("/parties", response_model=list[PartyOut])
def list_parties(
    role: str | None = None,
    _: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[PartyOut]:
    def load() -> list[PartyOut]:
        stmt = select(Party).order_by(Party.id.desc())
        if role:
            stmt = stmt.where(Party.party_roles.contains([role]))
        rows = db.execute(stmt).scalars().all()
        return [PartyOut.model_validate(r) for r in rows]

    return get_or_set(f"foundation:parties:{role or 'all'}", REFERENCE_CACHE_TTL_SECONDS, load)


@router.post("/parties", response_model=PartyOut, status_code=201)
def create_party(
    payload: PartyCreateRequest,
    actor: CurrentUser = Depends(require_roles("owner", "finance_approver", "finance_clerk", "ops_clerk")),
    db: Session = Depends(get_db),
) -> PartyOut:
    return PartyOut.model_validate(service.create_party(db, payload, actor))


@router.get("/currencies", response_model=list[CurrencyOut])
def list_currencies(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> list[CurrencyOut]:
    def load() -> list[CurrencyOut]:
        rows = db.execute(select(Currency).order_by(Currency.code)).scalars().all()
        return [CurrencyOut.model_validate(r) for r in rows]

    return get_or_set("foundation:currencies", REFERENCE_CACHE_TTL_SECONDS, load)


@router.post("/currencies", response_model=CurrencyOut, status_code=201)
def create_currency(
    payload: CurrencyCreateRequest,
    actor: CurrentUser = Depends(require_roles("owner", "finance_approver")),
    db: Session = Depends(get_db),
) -> CurrencyOut:
    return CurrencyOut.model_validate(service.create_currency(db, payload, actor))


@router.get("/uoms", response_model=list[UomOut])
def list_uoms(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> list[UomOut]:
    def load() -> list[UomOut]:
        rows = db.execute(select(Uom).order_by(Uom.code)).scalars().all()
        return [UomOut.model_validate(r) for r in rows]

    return get_or_set("foundation:uoms", REFERENCE_CACHE_TTL_SECONDS, load)


@router.post("/uoms", response_model=UomOut, status_code=201)
def create_uom(
    payload: UomCreateRequest,
    actor: CurrentUser = Depends(require_roles("owner", "finance_approver")),
    db: Session = Depends(get_db),
) -> UomOut:
    return UomOut.model_validate(service.create_uom(db, payload, actor))


@router.get("/tax-rates", response_model=list[TaxRateOut])
def list_tax_rates(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> list[TaxRateOut]:
    def load() -> list[TaxRateOut]:
        rows = db.execute(select(TaxRate).order_by(TaxRate.id)).scalars().all()
        return [
            TaxRateOut(
                id=r.id,
                code=r.code,
                name=r.name,
                rate=str(r.rate),
                tax_basis=r.tax_basis,
                effective_from=r.effective_from,
                effective_to=r.effective_to,
                is_active=r.is_active,
            )
            for r in rows
        ]

    return get_or_set("foundation:tax_rates", REFERENCE_CACHE_TTL_SECONDS, load)


@router.post("/tax-rates", response_model=TaxRateOut, status_code=201)
def create_tax_rate(
    payload: TaxRateCreateRequest,
    actor: CurrentUser = Depends(require_roles("owner", "finance_approver")),
    db: Session = Depends(get_db),
) -> TaxRateOut:
    r = service.create_tax_rate(db, payload, actor)
    return TaxRateOut(
        id=r.id,
        code=r.code,
        name=r.name,
        rate=str(r.rate),
        tax_basis=r.tax_basis,
        effective_from=r.effective_from,
        effective_to=r.effective_to,
        is_active=r.is_active,
    )


class TableColumnPrefItem(BaseModel):
    key: str = Field(min_length=1, max_length=64)
    visible: bool = True
    order: int = 0


class TablePreferencePayload(BaseModel):
    columns: list[TableColumnPrefItem] = Field(default_factory=list)


@router.get("/table-preferences/{table_key}")
def get_table_preference(
    table_key: str,
    actor: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    key = table_key.strip()[:80]

    def load() -> list[object]:
        pref = db.execute(
            select(UserTablePreference).where(
                UserTablePreference.user_id == actor.id,
                UserTablePreference.table_key == key,
            )
        ).scalar_one_or_none()
        return pref.columns_json if pref else []

    columns = get_or_set(
        f"foundation:table_pref:{actor.id}:{key}",
        TABLE_PREFERENCE_CACHE_TTL_SECONDS,
        load,
    )
    return {"table_key": table_key, "columns": columns}


@router.put("/table-preferences/{table_key}")
def save_table_preference(
    table_key: str,
    payload: TablePreferencePayload,
    actor: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    key = table_key.strip()[:80]
    cols = [c.model_dump() for c in payload.columns]
    pref = db.execute(
        select(UserTablePreference).where(
            UserTablePreference.user_id == actor.id,
            UserTablePreference.table_key == key,
        )
    ).scalar_one_or_none()
    if pref:
        pref.columns_json = cols
    else:
        pref = UserTablePreference(user_id=actor.id, table_key=key, columns_json=cols)
        db.add(pref)
    db.commit()
    invalidate_cache(f"foundation:table_pref:{actor.id}:{key}")
    return {"table_key": key, "columns": cols}


@router.delete("/table-preferences/{table_key}")
def reset_table_preference(
    table_key: str,
    actor: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    key = table_key.strip()[:80]
    pref = db.execute(
        select(UserTablePreference).where(
            UserTablePreference.user_id == actor.id,
            UserTablePreference.table_key == key,
        )
    ).scalar_one_or_none()
    if pref:
        db.delete(pref)
        db.commit()
    invalidate_cache(f"foundation:table_pref:{actor.id}:{key}")
    return {"table_key": table_key, "columns": []}

class EmployeeBinding(BaseModel):
    username: str = Field(min_length=1, max_length=128)


@router.put("/parties/{party_id}/employee", response_model=PartyOut)
def bind_employee(party_id: int, payload: EmployeeBinding,
                  actor: CurrentUser = Depends(require_roles("owner", "finance_approver")),
                  db: Session = Depends(get_db)):
    party = db.scalar(select(Party).where(Party.id == party_id).with_for_update())
    user = db.scalar(select(User).where(User.username == payload.username.strip(), User.is_active.is_(True)).with_for_update())
    if not party or not party.is_active or "employee" not in party.party_roles or not user:
        raise AppError("INVALID_EMPLOYEE", "请选择有效员工档案和已启用账号", status_code=409)
    if party.employee_user_id not in (None, user.id) or db.scalar(select(Party.id).where(
        Party.employee_user_id == user.id, Party.entity_id == party.entity_id, Party.id != party.id)):
        raise AppError("EMPLOYEE_BOUND", "员工或账号已有绑定，请核对原档案", status_code=409)
    party.employee_user_id = user.id
    service.write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
        action="party.employee.bind", resource_type="party", resource_id=party.id,
        after_snapshot={"employee_user_id": user.id}, ip_address=actor.ip_address)
    db.commit()
    invalidate_cache("foundation:parties")
    return PartyOut.model_validate(party)
