"""Transparent match scores with category breakdown and visible disqualifiers."""

import json
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.db import session_scope
from app.models.job import Job
from app.models.matching import JobMatch
from app.models.user import User
from app.services.matching import AI_ESCALATION_NOTE, get_match, score_job

router = APIRouter(tags=["matching"])


class MatchOut(BaseModel):
    job_id: uuid.UUID
    score: int
    display_score: int
    prominence_cap: int
    breakdown: dict[str, dict[str, Any]]
    disqualifiers: list[dict[str, str]]
    has_disqualifier: bool
    ai_escalation_available: bool
    ai_escalation_note: str | None
    scored_at: datetime


def _owned_job(session: Session, job_id: uuid.UUID, user_id: uuid.UUID) -> Job:
    job = session.get(Job, job_id)
    if job is None or job.created_by != user_id:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


def _out(match: JobMatch) -> MatchOut:
    return MatchOut(
        job_id=match.job_id,
        score=match.score,
        display_score=match.display_score,
        prominence_cap=match.prominence_cap,
        breakdown=json.loads(match.breakdown),
        disqualifiers=json.loads(match.disqualifiers),
        has_disqualifier=match.has_disqualifier,
        ai_escalation_available=match.ai_escalation_available,
        ai_escalation_note=AI_ESCALATION_NOTE if match.ai_escalation_available else None,
        scored_at=match.scored_at,
    )


@router.get("/jobs/{job_id}/match", response_model=MatchOut)
def read_match(job_id: uuid.UUID, user: User = Depends(get_current_user)) -> MatchOut:
    with session_scope() as session:
        _owned_job(session, job_id, user.id)
        match = get_match(session, job_id)
        if match is None:
            raise HTTPException(status_code=404, detail="Match not found")
        return _out(match)


@router.post("/jobs/{job_id}/match", response_model=MatchOut)
def score_job_endpoint(
    job_id: uuid.UUID, force: bool = False, user: User = Depends(get_current_user)
) -> MatchOut:
    with session_scope() as session:
        job = _owned_job(session, job_id, user.id)
        return _out(score_job(session, job, force=force))
