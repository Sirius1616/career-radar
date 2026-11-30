"""Uploaded CV files with per-user version history."""

import uuid

from sqlalchemy import ForeignKey, Integer, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, TimestampMixin, UuidPkMixin


class UploadedCvDocument(UuidPkMixin, TimestampMixin, Base):
    __tablename__ = "uploaded_cv_documents"
    __table_args__ = (
        UniqueConstraint("user_id", "version", name="uq_uploaded_cv_documents_user_version"),
        UniqueConstraint("user_id", "sha256", name="uq_uploaded_cv_documents_user_hash"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    storage_key: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    extracted_text: Mapped[str] = mapped_column(Text, nullable=False)
