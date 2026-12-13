from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import BigInteger, CheckConstraint, Date, DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class SystemMeta(Base):
    """System-wide baseline metadata (created at stage 0)."""

    __tablename__ = "system_meta"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    schema_epoch: Mapped[str] = mapped_column(String(32), nullable=False)
    app_version: Mapped[str] = mapped_column(String(32), nullable=False)
    base_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    opening_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class OpsCapacitySample(Base):
    """One non-business capacity observation per project and UTC day."""

    __tablename__ = "ops_capacity_samples"
    __table_args__ = (CheckConstraint("used_bytes >= 0", name="ops_capacity_nonnegative"),)

    target_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    sample_day: Mapped[date] = mapped_column(Date, primary_key=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)

