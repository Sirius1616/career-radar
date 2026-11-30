"""Built-in workflow handlers shared by scheduled runs and manual triggers."""

import importlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.application import Application, Submission
from app.models.job import Job
from app.models.sponsorship import SponsorshipClassification
from app.models.user import User
from app.queue import enqueue_task
from app.scraping import FetchError, fetch_page
from app.services.sponsorship import classify_sponsorship
from app.services.submissions import SubmissionTransport, check_due_submissions

WorkflowHandler = Callable[[Session, datetime], dict[str, Any]]
HANDLERS: dict[str, WorkflowHandler] = {}


def register_workflow(name: str) -> Callable[[WorkflowHandler], WorkflowHandler]:
    def decorator(handler: WorkflowHandler) -> WorkflowHandler:
        HANDLERS[name] = handler
        return handler

    return decorator


def _bucket(now: datetime, hours: int) -> datetime:
    value = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    return value - timedelta(hours=value.hour % hours)


def _load_submission_transport() -> SubmissionTransport | None:
    path = get_settings().scheduler_submission_transport
    if not path:
        return None
    module_name, separator, attribute = path.partition(":")
    if not separator or not module_name or not attribute:
        raise ValueError("scheduler_submission_transport must be module:attribute")
    factory = getattr(importlib.import_module(module_name), attribute)
    if not callable(factory):
        raise ValueError("scheduler_submission_transport must reference a callable")
    return cast(SubmissionTransport, factory())


@register_workflow("discovery")
def run_discovery_workflow(session: Session, now: datetime) -> dict[str, Any]:
    user_ids = [
        str(item) for item in session.scalars(select(User.id).where(User.is_active.is_(True))).all()
    ]
    window = _bucket(now, 3)
    for user_id in user_ids:
        enqueue_task(
            "discovery.run",
            {"user_id": user_id},
            idempotency_key=f"scheduled:discovery:{window:%Y%m%d%H}:{user_id}",
        )
    return {
        "workflow": "discovery",
        "users": len(user_ids),
        "queued": len(user_ids),
        "window": window.isoformat(),
    }


@register_workflow("historical_discovery")
def run_historical_discovery_workflow(session: Session, now: datetime) -> dict[str, Any]:
    user_ids = [
        str(item) for item in session.scalars(select(User.id).where(User.is_active.is_(True))).all()
    ]
    window = _bucket(now, 24)
    for user_id in user_ids:
        enqueue_task(
            "discovery.run",
            {"user_id": user_id, "historical": True},
            idempotency_key=f"scheduled:historical:{window:%Y%m%d}:{user_id}",
        )
    return {
        "workflow": "historical_discovery",
        "users": len(user_ids),
        "queued": len(user_ids),
        "window": window.isoformat(),
    }


@register_workflow("availability_recheck")
def run_availability_recheck_workflow(session: Session, now: datetime) -> dict[str, Any]:
    cutoff = now.astimezone(UTC) - timedelta(hours=12)
    jobs = session.scalars(
        select(Job).where(
            Job.status.notin_(("closed", "unavailable")),
            or_(Job.last_checked_at.is_(None), Job.last_checked_at <= cutoff),
        )
    ).all()
    checked = 0
    unavailable = 0
    for job in jobs:
        try:
            fetch_page(job.source_url)
        except FetchError:
            job.status = "unavailable"
            unavailable += 1
        else:
            checked += 1
            job.last_seen_at = now
        job.last_checked_at = now
    return {
        "workflow": "availability_recheck",
        "checked": checked,
        "unavailable": unavailable,
        "total": len(jobs),
    }


@register_workflow("sponsorship_verification")
def run_sponsorship_verification_workflow(session: Session, now: datetime) -> dict[str, Any]:
    cutoff = now.astimezone(UTC) - timedelta(days=7)
    jobs = session.scalars(
        select(Job)
        .outerjoin(SponsorshipClassification, SponsorshipClassification.job_id == Job.id)
        .where(
            or_(
                SponsorshipClassification.id.is_(None),
                SponsorshipClassification.verified_at <= cutoff,
            )
        )
    ).all()
    for job in jobs:
        classify_sponsorship(session, job)
    return {"workflow": "sponsorship_verification", "verified": len(jobs)}


@register_workflow("application_checks")
def run_application_checks_workflow(session: Session, now: datetime) -> dict[str, Any]:
    due = (
        session.scalar(
            select(func.count())
            .select_from(Submission)
            .join(Application, Submission.application_id == Application.id)
            .where(Application.follow_up_at <= now)
        )
        or 0
    )
    transport = _load_submission_transport()
    if transport is None:
        return {
            "workflow": "application_checks",
            "due": due,
            "checked": 0,
            "skipped": due,
        }
    checked = check_due_submissions(session, transport=transport, now=now)
    return {
        "workflow": "application_checks",
        "due": len(checked),
        "checked": len(checked),
        "skipped": 0,
    }
