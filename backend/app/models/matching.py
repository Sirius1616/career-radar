"""Stored deterministic match score, breakdown and visible disqualifiers."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, TimestampMixin, UuidPkMixin


class JobMatch(UuidPkMixin, TimestampMixin, Base):
    __tablename__ = "job_matches"

    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    display_score: Mapped[int] = mapped_column(Integer, nullable=False)
    prominence_cap: Mapped[int] = mapped_column(Integer, nullable=False)
    breakdown: Mapped[str] = mapped_column(Text, nullable=False)
    disqualifiers: Mapped[str] = mapped_column(Text, nullable=False, server_default="[]")
    has_disqualifier: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    ai_escalation_available: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    scored_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
