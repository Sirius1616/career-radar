"""Sponsorship stance classification with evidence and provenance."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, TimestampMixin, UuidPkMixin


class SponsorshipClass(StrEnum):
    EXPLICITLY_AVAILABLE = "explicitly_available"
    POTENTIALLY_AVAILABLE = "potentially_available"
    NOT_MENTIONED = "not_mentioned"
    EXPLICITLY_UNAVAILABLE = "explicitly_unavailable"
    UNCLEAR = "unclear"


class SponsorshipClassification(UuidPkMixin, TimestampMixin, Base):
    __tablename__ = "sponsorship_classifications"

    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(30), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    evidence: Mapped[str] = mapped_column(Text, nullable=False, server_default="[]")
    source_urls: Mapped[str] = mapped_column(Text, nullable=False, server_default="[]")
    verified_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    ai_model: Mapped[str | None] = mapped_column(String(60), nullable=True)
    escalations: Mapped[int] = mapped_column(nullable=False, server_default="0")
    classification_failed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
