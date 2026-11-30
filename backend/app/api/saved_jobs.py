"""Saved jobs, workflow state, detail and comparison APIs."""

import json
import uuid
from datetime import datetime
from typing import Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.db import session_scope
from app.models.employer import Employer
from app.models.job import Job
from app.models.matching import JobMatch
from app.models.saved_job import SavedJob
from app.models.sponsorship import SponsorshipClassification
from app.models.user import User

router = APIRouter(tags=["saved-jobs"])

SavedStatus = Literal["saved", "interesting", "rejected", "applied"]
ApplicationStatus = Literal[
    "not_applied", "preparing", "submitted", "interviewing", "offer", "rejected"
]


class SavedJobOut(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID
    status: SavedStatus
    application_status: ApplicationStatus
    saved_at: datetime
    updated_at: datetime


class StatusUpdateIn(BaseModel):
    status: SavedStatus
    application_status: ApplicationStatus | None = None


class CompareIn(BaseModel):
    job_ids: list[uuid.UUID] = Field(min_length=2, max_length=5)

    @model_validator(mode="after")
    def unique_job_ids(self) -> "CompareIn":
        if len(set(self.job_ids)) != len(self.job_ids):
            raise ValueError("job_ids must be unique")
        return self


class JobDetailOut(BaseModel):
    job_id: uuid.UUID
    title: str
    employer_name: str
    employer_career_url: str
    source_url: str
    description: str
    location: str | None
    published_at: datetime | None
    first_seen_at: datetime
    last_seen_at: datetime
    last_checked_at: datetime | None
    job_status: str
    provenance: dict[str, Any]
    sponsorship: dict[str, Any] | None
    match: dict[str, Any] | None
    saved: SavedJobOut | None


class ComparisonOut(BaseModel):
    jobs: list[JobDetailOut]


def _owned_job(session: Session, job_id: uuid.UUID, user_id: uuid.UUID) -> Job:
    job = session.get(Job, job_id)
    if job is None or job.created_by != user_id:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


def _saved_out(saved: SavedJob) -> SavedJobOut:
    return SavedJobOut(
        id=saved.id,
        job_id=saved.job_id,
        status=cast(SavedStatus, saved.status),
        application_status=cast(ApplicationStatus, saved.application_status),
        saved_at=saved.saved_at,
        updated_at=saved.updated_at,
    )


def _detail(session: Session, job: Job) -> JobDetailOut:
    employer = session.get(Employer, job.employer_id)
    match = session.scalar(select(JobMatch).where(JobMatch.job_id == job.id))
    sponsorship = session.scalar(
        select(SponsorshipClassification).where(SponsorshipClassification.job_id == job.id)
    )
    saved = session.scalar(
        select(SavedJob).where(SavedJob.user_id == job.created_by, SavedJob.job_id == job.id)
    )
    match_out = None
    if match is not None:
        match_out = {
            "score": match.score,
            "display_score": match.display_score,
            "prominence_cap": match.prominence_cap,
            "breakdown": json.loads(match.breakdown),
            "disqualifiers": json.loads(match.disqualifiers),
            "has_disqualifier": match.has_disqualifier,
            "ai_escalation_available": match.ai_escalation_available,
            "scored_at": match.scored_at,
        }
    sponsorship_out = None
    if sponsorship is not None:
        sponsorship_out = {
            "classification": sponsorship.classification,
            "confidence": sponsorship.confidence,
            "evidence": json.loads(sponsorship.evidence),
            "source_urls": json.loads(sponsorship.source_urls),
            "verified_at": sponsorship.verified_at,
            "classification_failed": sponsorship.classification_failed,
        }
    return JobDetailOut(
        job_id=job.id,
        title=job.title,
        employer_name=employer.name if employer else "",
        employer_career_url=employer.career_url if employer else "",
        source_url=job.source_url,
        description=job.description,
        location=job.location,
        published_at=job.published_at,
        first_seen_at=job.first_seen_at,
        last_seen_at=job.last_seen_at,
        last_checked_at=job.last_checked_at,
        job_status=job.status,
        provenance={
            "feed_metadata": json.loads(job.feed_metadata or "{}"),
            "dedupe_key": job.dedupe_key,
            "description_format": job.description_format,
        },
        sponsorship=sponsorship_out,
        match=match_out,
        saved=_saved_out(saved) if saved is not None else None,
    )


@router.post("/jobs/{job_id}/save", response_model=SavedJobOut)
def save_job(job_id: uuid.UUID, user: User = Depends(get_current_user)) -> SavedJobOut:
    with session_scope() as session:
        _owned_job(session, job_id, user.id)
        saved = session.scalar(
            select(SavedJob).where(SavedJob.user_id == user.id, SavedJob.job_id == job_id)
        )
        if saved is not None:
            return _saved_out(saved)
        saved = SavedJob(user_id=user.id, job_id=job_id)
        session.add(saved)
        session.flush()
        return _saved_out(saved)


@router.get("/saved-jobs", response_model=list[SavedJobOut])
def list_saved_jobs(user: User = Depends(get_current_user)) -> list[SavedJobOut]:
    with session_scope() as session:
        rows = session.scalars(
            select(SavedJob)
            .where(SavedJob.user_id == user.id)
            .order_by(SavedJob.saved_at.desc())
        ).all()
        return [_saved_out(row) for row in rows]


@router.patch("/jobs/{job_id}/status", response_model=SavedJobOut)
def update_job_status(
    job_id: uuid.UUID, payload: StatusUpdateIn, user: User = Depends(get_current_user)
) -> SavedJobOut:
    with session_scope() as session:
        _owned_job(session, job_id, user.id)
        saved = session.scalar(
            select(SavedJob).where(SavedJob.user_id == user.id, SavedJob.job_id == job_id)
        )
        if saved is None:
            saved = SavedJob(user_id=user.id, job_id=job_id, status=payload.status)
            session.add(saved)
        else:
            saved.status = payload.status
        if payload.application_status is not None:
            saved.application_status = payload.application_status
        elif payload.status == "applied" and saved.application_status == "not_applied":
            saved.application_status = "submitted"
        session.flush()
        return _saved_out(saved)


@router.get("/jobs/{job_id}/detail", response_model=JobDetailOut)
def job_detail(job_id: uuid.UUID, user: User = Depends(get_current_user)) -> JobDetailOut:
    with session_scope() as session:
        return _detail(session, _owned_job(session, job_id, user.id))


@router.post("/jobs/compare", response_model=ComparisonOut)
def compare_jobs(payload: CompareIn, user: User = Depends(get_current_user)) -> ComparisonOut:
    with session_scope() as session:
        return ComparisonOut(
            jobs=[
                _detail(session, _owned_job(session, job_id, user.id))
                for job_id in payload.job_ids
            ]
        )
