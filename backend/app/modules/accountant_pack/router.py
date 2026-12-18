from __future__ import annotations

from io import BytesIO
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.foundation.deps import CurrentUser, require_roles
from . import service

router = APIRouter(prefix="/api/v1/accountant-pack", tags=["accountant-pack"])

READ_ROLES = ("owner", "finance_approver", "finance_clerk", "ops_clerk")
WRITE_ROLES = ("owner", "finance_approver", "finance_clerk")


class MailConfigIn(BaseModel):
    smtp_host: str = Field(min_length=1, max_length=128)
    smtp_port: int = Field(ge=1, le=65535, default=465)
    smtp_username: str = Field(min_length=1, max_length=128)
    smtp_password: str | None = Field(default=None, max_length=256)
    smtp_from: str | None = Field(default=None, max_length=128)
    default_to: str | None = Field(default=None, max_length=512)
    default_cc: str | None = Field(default=None, max_length=512)


class SendEmailIn(BaseModel):
    entity_id: int = Field(ge=1)
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    to_addrs: list[str] = Field(min_length=1)
    cc_addrs: list[str] = Field(default_factory=list)
    subject: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=1000)


@router.get("/overview")
def monthly_overview(
    entity_id: int = Query(..., ge=1),
    year: int = Query(..., ge=2000, le=2100),
    month: int = Query(..., ge=1, le=12),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*READ_ROLES)),
):
    return service.get_monthly_overview(db, entity_id, year, month)


@router.get("/export")
def export_monthly_workbook(
    entity_id: int = Query(..., ge=1),
    year: int = Query(..., ge=2000, le=2100),
    month: int = Query(..., ge=1, le=12),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*READ_ROLES)),
):
    overview = service.get_monthly_overview(db, entity_id, year, month)
    xlsx_bytes, filename = service.build_monthly_workbook_bytes(overview)
    encoded_name = quote(filename)
    return StreamingResponse(
        BytesIO(xlsx_bytes),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}"},
    )


@router.get("/mail-config")
def get_mail_config(_: CurrentUser = Depends(require_roles(*READ_ROLES))):
    return service.get_mail_status()


@router.put("/mail-config")
def update_mail_config(
    payload: MailConfigIn,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles("owner")),
):
    return service.save_mail_config(
        smtp_host=payload.smtp_host,
        smtp_port=payload.smtp_port,
        smtp_username=payload.smtp_username,
        smtp_password=payload.smtp_password,
        smtp_from=payload.smtp_from,
        default_to=payload.default_to,
        default_cc=payload.default_cc,
        db=db,
        actor=actor,
    )


@router.post("/send-email")
def send_monthly_pack_email(
    payload: SendEmailIn,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_roles(*WRITE_ROLES)),
):
    return service.send_monthly_email(
        db,
        entity_id=payload.entity_id,
        year=payload.year,
        month=payload.month,
        to_addrs=payload.to_addrs,
        cc_addrs=payload.cc_addrs,
        subject=payload.subject,
        note=payload.note,
        actor_username=user.display_name or user.username,
    )
