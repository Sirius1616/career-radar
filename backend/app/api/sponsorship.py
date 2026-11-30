"""Sponsorship endpoints: trigger classification and inspect stance with evidence."""

import json
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.db import session_scope
from app.models.job import Job
from app.models.sponsorship import SponsorshipClassification
from app.models.user import User
from app.services.sponsorship import classify_sponsorship, get_sponsorship

router = APIRouter(prefix="/jobs", tags=["sponsorship"])


class EvidenceOut(BaseModel):
    text: str
    start: int
    end: int
    source_url: str


class SponsorshipOut(BaseModel):
    job_id: uuid.UUID
    classification: str
    confidence: float
    evidence: list[EvidenceOut]
    source_urls: list[str]
    verified_at: datetime
    content_hash: str
    ai_model: str | None
    escalations: int
    classification_failed: bool


def _to_out(record: SponsorshipClassification) -> SponsorshipOut:
    return SponsorshipOut(
        job_id=record.job_id,
        classification=record.classification,
        confidence=record.confidence,
        evidence=[EvidenceOut(**item) for item in json.loads(record.evidence)],
        source_urls=json.loads(record.source_urls),
        verified_at=record.verified_at,
        content_hash=record.content_hash,
        ai_model=record.ai_model,
        escalations=record.escalations,
        classification_failed=record.classification_failed,
    )


def _owned_job(session: Session, job_id: uuid.UUID, user_id: uuid.UUID) -> Job:
    job = session.get(Job, job_id)
    if job is None or job.created_by != user_id:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.post("/{job_id}/sponsorship", response_model=SponsorshipOut)
def classify_job_sponsorship(
    job_id: uuid.UUID, user: User = Depends(get_current_user)
) -> SponsorshipOut:
    with session_scope() as session:
        job = _owned_job(session, job_id, user.id)
        return _to_out(classify_sponsorship(session, job))


@router.get("/{job_id}/sponsorship", response_model=SponsorshipOut)
def get_job_sponsorship(
    job_id: uuid.UUID, user: User = Depends(get_current_user)
) -> SponsorshipOut:
    with session_scope() as session:
        _owned_job(session, job_id, user.id)
        record = get_sponsorship(session, str(job_id))
        if record is None:
            raise HTTPException(status_code=404, detail="Sponsorship not classified yet")
        return _to_out(record)
