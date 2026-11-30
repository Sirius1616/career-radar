"""Availability endpoints: re-check vacancies and inspect recheck outcomes."""

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.db import session_scope
from app.models.job import Job
from app.models.user import User
from app.services.availability import RecheckReport, recheck_job, run_availability_recheck

router = APIRouter(tags=["availability"])


class RecheckOut(BaseModel):
    job_id: uuid.UUID
    title: str
    previous: str
    current: str
    source: str
    needs_reanalysis: bool


class RecheckReportOut(BaseModel):
    jobs_checked: int
    jobs_open: int
    jobs_closed: int
    jobs_unknown: int
    jobs_needing_reanalysis: int
    results: list[RecheckOut]


def _owned_job(session: Session, job_id: uuid.UUID, user_id: uuid.UUID) -> Job:
    job = session.get(Job, job_id)
    if job is None or job.created_by != user_id:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.post("/jobs/{job_id}/recheck", response_model=RecheckOut)
def recheck_single_job(
    job_id: uuid.UUID, user: User = Depends(get_current_user)
) -> RecheckOut:
    with session_scope() as session:
        job = _owned_job(session, job_id, user.id)
        return RecheckOut(**recheck_job(session, job).to_dict())


@router.post("/availability/recheck", response_model=RecheckReportOut)
def recheck_saved_jobs(user: User = Depends(get_current_user)) -> RecheckReportOut:
    with session_scope() as session:
        report: RecheckReport = run_availability_recheck(session, user.id)
        return RecheckReportOut(**report.to_dict())
