"""Security audit events and Postgres-backed rate limit counters."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, TimestampMixin, UuidPkMixin


class SecurityEvent(UuidPkMixin, TimestampMixin, Base):
    __tablename__ = "security_events"

    event_type: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)


class RateLimitCounter(UuidPkMixin, TimestampMixin, Base):
    __tablename__ = "rate_limit_counters"
    __table_args__ = (
        UniqueConstraint(
            "bucket",
            "identity",
            "window_start",
            name="uq_rate_limit_counters_window",
        ),
    )

    bucket: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    identity: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
