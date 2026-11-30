"""Nigeria-based eligibility endpoints backed by the editable route knowledge base."""

import json
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.db import session_scope
from app.models.eligibility import EligibilityAssessment, EligibilityRoute
from app.models.job import Job
from app.models.user import User
from app.services.eligibility import assess_eligibility, get_assessment, is_due

router = APIRouter(tags=["eligibility"])


class EligibilityOut(BaseModel):
    job_id: uuid.UUID
    route_slug: str | None
    outlook: str
    details: dict[str, Any]
    assessed_at: datetime
    next_verification_at: datetime
    due: bool


class RouteOut(BaseModel):
    slug: str
    country: str
    currency: str
    salary_threshold_annual: int
    requirements_url: str


def _owned_job(session: Session, job_id: uuid.UUID, user_id: uuid.UUID) -> Job:
    job = session.get(Job, job_id)
    if job is None or job.created_by != user_id:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


def _out(assessment: EligibilityAssessment) -> EligibilityOut:
    return EligibilityOut(
        job_id=assessment.job_id,
        route_slug=assessment.route_slug,
        outlook=assessment.outlook,
        details=json.loads(assessment.details),
        assessed_at=assessment.assessed_at,
        next_verification_at=assessment.next_verification_at,
        due=is_due(assessment),
    )


@router.get("/jobs/{job_id}/eligibility", response_model=EligibilityOut)
def read_eligibility(
    job_id: uuid.UUID, user: User = Depends(get_current_user)
) -> EligibilityOut:
    with session_scope() as session:
        _owned_job(session, job_id, user.id)
        assessment = get_assessment(session, job_id)
        if assessment is None:
            raise HTTPException(status_code=404, detail="Assessment not found")
        return _out(assessment)


@router.post("/jobs/{job_id}/eligibility", response_model=EligibilityOut)
def assess_job_eligibility(
    job_id: uuid.UUID, force: bool = False, user: User = Depends(get_current_user)
) -> EligibilityOut:
    with session_scope() as session:
        job = _owned_job(session, job_id, user.id)
        return _out(assess_eligibility(session, job, force=force))


@router.get("/eligibility/routes", response_model=list[RouteOut])
def list_routes(user: User = Depends(get_current_user)) -> list[RouteOut]:
    with session_scope() as session:
        routes = session.scalars(
            select(EligibilityRoute).where(EligibilityRoute.active.is_(True)).order_by(
                EligibilityRoute.country
            )
        ).all()
        return [
            RouteOut(
                slug=route.slug,
                country=route.country,
                currency=route.currency,
                salary_threshold_annual=route.salary_threshold_annual,
                requirements_url=route.requirements_url,
            )
            for route in routes
        ]
