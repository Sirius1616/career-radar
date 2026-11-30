"""Application workflow state machine with audit logging."""

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.application import Application, ApplicationEvent
from app.models.cv_document import CvDocument
from app.models.job import Job
from app.models.outreach import CoverLetter

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"ready", "withdrawn"},
    "ready": {"submitted", "draft", "withdrawn"},
    "submitted": {"interview", "rejected", "withdrawn"},
    "interview": {"offer", "rejected", "withdrawn"},
    "offer": {"withdrawn"},
    "rejected": set(),
    "withdrawn": set(),
}


def _approved(
    session: Session,
    model: type[CvDocument] | type[CoverLetter],
    document_id: uuid.UUID,
    user_id: uuid.UUID,
) -> bool:
    document = session.scalar(
        select(model).where(
            model.id == document_id, model.user_id == user_id, model.approved.is_(True)
        )
    )
    return document is not None


def create_application(
    session: Session,
    job: Job,
    *,
    cv_document_id: uuid.UUID | None = None,
    cover_letter_id: uuid.UUID | None = None,
    answers: dict[str, str] | None = None,
) -> Application:
    duplicate = session.scalar(
        select(Application).where(
            Application.user_id == job.created_by, Application.job_id == job.id
        )
    )
    if duplicate is not None:
        raise ValueError("Application already exists for this job")
    if cv_document_id is not None and not _approved(
        session, CvDocument, cv_document_id, job.created_by
    ):
        raise ValueError("Only an approved CV can be attached")
    if cover_letter_id is not None and not _approved(
        session, CoverLetter, cover_letter_id, job.created_by
    ):
        raise ValueError("Only an approved cover letter can be attached")
    application = Application(
        user_id=job.created_by,
        job_id=job.id,
        state="draft",
        cv_document_id=cv_document_id,
        cover_letter_id=cover_letter_id,
        answers=json.dumps(answers or {}, sort_keys=True),
    )
    session.add(application)
    session.flush()
    session.add(
        ApplicationEvent(
            application_id=application.id,
            from_state=None,
            to_state="draft",
            actor_id=job.created_by,
            detail="application_created",
            created_at=datetime.now(UTC),
        )
    )
    session.flush()
    return application


def transition(
    session: Session,
    application: Application,
    *,
    to_state: str,
    actor_id: uuid.UUID,
    reason: str | None = None,
    submission_confirmation: dict[str, Any] | None = None,
    follow_up_at: datetime | None = None,
) -> Application:
    if to_state not in ALLOWED_TRANSITIONS.get(application.state, set()):
        raise ValueError(f"Invalid transition: {application.state} -> {to_state}")
    if to_state == "submitted" and submission_confirmation is None:
        raise ValueError("Submission confirmation is required")
    from_state = application.state
    application.state = to_state
    if submission_confirmation is not None:
        application.submission_confirmation = json.dumps(submission_confirmation, sort_keys=True)
    if follow_up_at is not None:
        application.follow_up_at = follow_up_at
    session.add(
        ApplicationEvent(
            application_id=application.id,
            from_state=from_state,
            to_state=to_state,
            actor_id=actor_id,
            reason=reason,
            detail=json.dumps({"follow_up_at": follow_up_at.isoformat()})
            if follow_up_at
            else None,
            created_at=datetime.now(UTC),
        )
    )
    session.flush()
    return application


def get_application(
    session: Session, application_id: uuid.UUID, user_id: uuid.UUID
) -> Application | None:
    return session.scalar(
        select(Application).where(
            Application.id == application_id, Application.user_id == user_id
        )
    )


def events_for(session: Session, application_id: uuid.UUID) -> list[ApplicationEvent]:
    return list(
        session.scalars(
            select(ApplicationEvent)
            .where(ApplicationEvent.application_id == application_id)
            .order_by(ApplicationEvent.created_at.asc())
        ).all()
    )
