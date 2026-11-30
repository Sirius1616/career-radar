"""Nigeria-based eligibility: editable visa-route knowledge base and assessments."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, TimestampMixin, UuidPkMixin


class EligibilityRoute(UuidPkMixin, TimestampMixin, Base):
    """Editable route requirements; values are data, never hardcoded in logic."""

    __tablename__ = "eligibility_routes"

    slug: Mapped[str] = mapped_column(String(60), nullable=False, unique=True, index=True)
    country: Mapped[str] = mapped_column(String(100), nullable=False)
    location_keywords: Mapped[str] = mapped_column(Text, nullable=False)
    occupation_keywords: Mapped[str] = mapped_column(Text, nullable=False)
    currency: Mapped[str] = mapped_column(String(10), nullable=False)
    salary_threshold_annual: Mapped[int] = mapped_column(Integer, nullable=False)
    required_evidence: Mapped[str] = mapped_column(Text, nullable=False)
    requirements_url: Mapped[str] = mapped_column(String(500), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")


class EligibilityAssessment(UuidPkMixin, TimestampMixin, Base):
    """Stored, citable assessment for one job and user."""

    __tablename__ = "eligibility_assessments"

    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    route_slug: Mapped[str | None] = mapped_column(String(60), nullable=True)
    outlook: Mapped[str] = mapped_column(String(20), nullable=False)
    details: Mapped[str] = mapped_column(Text, nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    assessed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    next_verification_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
