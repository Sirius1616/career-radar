"""Authorised submission execution and status-check workflow hooks."""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.application import (
    Application,
    ApplicationEvent,
    Submission,
    SubmissionAuthorization,
)
from app.services.applications import ALLOWED_TRANSITIONS, transition

STATUS_TO_STATE = {
    "interview": "interview",
    "offer": "offer",
    "rejected": "rejected",
    "withdrawn": "withdrawn",
}


@dataclass(frozen=True)
class SubmissionReceipt:
    reference: str
    confirmation: dict[str, Any]
    status: str = "submitted"


@dataclass(frozen=True)
class StatusUpdate:
    status: str
    detail: dict[str, Any] | None = None


class SubmissionTransport(Protocol):
    name: str

    def submit(self, payload: dict[str, Any]) -> SubmissionReceipt: ...

    def check_status(self, reference: str) -> StatusUpdate: ...


def _payload_digest(payload: dict[str, Any]) -> str:
    try:
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    except TypeError as error:
        raise ValueError("Submission payload must be JSON serializable") from error
    return hashlib.sha256(encoded.encode()).hexdigest()


def _require_reviewed_draft(payload: dict[str, Any]) -> None:
    draft = payload.get("form_draft")
    if (
        not isinstance(draft, dict)
        or draft.get("can_submit") is not True
        or draft.get("submission_blocked") is not False
    ):
        raise PermissionError("A cleared form draft is required before authorisation")


def authorize_submission(
    session: Session,
    application: Application,
    *,
    payload: dict[str, Any],
    user_id: uuid.UUID,
) -> SubmissionAuthorization:
    if application.user_id != user_id:
        raise PermissionError("Application does not belong to this user")
    if application.state != "ready":
        raise ValueError("Application must be ready before authorisation")
    _require_reviewed_draft(payload)

    digest = _payload_digest(payload)
    existing = session.scalar(
        select(SubmissionAuthorization).where(
            SubmissionAuthorization.application_id == application.id,
            SubmissionAuthorization.user_id == user_id,
            SubmissionAuthorization.payload_hash == digest,
            SubmissionAuthorization.approved.is_(True),
        )
    )
    if existing is not None:
        if existing.used_at is not None:
            raise PermissionError("This submission has already been authorised and used")
        return existing

    authorization = SubmissionAuthorization(
        application_id=application.id,
        user_id=user_id,
        payload_hash=digest,
        approved=True,
    )
    session.add(authorization)
    session.flush()
    return authorization


def execute_submission(
    session: Session,
    application: Application,
    *,
    payload: dict[str, Any],
    transport: SubmissionTransport,
    user_id: uuid.UUID,
) -> Submission:
    if application.user_id != user_id:
        raise PermissionError("Application does not belong to this user")
    if application.state != "ready":
        raise ValueError("Application must be ready before submission")
    _require_reviewed_draft(payload)

    duplicate = session.scalar(
        select(Submission).where(Submission.application_id == application.id)
    )
    if duplicate is not None:
        raise ValueError("Application already submitted")

    digest = _payload_digest(payload)
    authorization = session.scalar(
        select(SubmissionAuthorization).where(
            SubmissionAuthorization.application_id == application.id,
            SubmissionAuthorization.user_id == user_id,
            SubmissionAuthorization.payload_hash == digest,
            SubmissionAuthorization.approved.is_(True),
            SubmissionAuthorization.used_at.is_(None),
        )
    )
    if authorization is None:
        raise PermissionError("Approved submission authorisation is required")

    receipt = transport.submit(payload)
    now = datetime.now(UTC)
    authorization.used_at = now
    submission = Submission(
        application_id=application.id,
        authorization_id=authorization.id,
        user_id=user_id,
        payload=json.dumps(payload, sort_keys=True),
        reference=receipt.reference,
        confirmation=json.dumps(receipt.confirmation, sort_keys=True),
        transport=transport.name,
        status=receipt.status,
        submitted_at=now,
    )
    session.add(submission)
    session.flush()
    transition(
        session,
        application,
        to_state="submitted",
        actor_id=user_id,
        reason="authorised_submission",
        submission_confirmation={**receipt.confirmation, "reference": receipt.reference},
        follow_up_at=now + timedelta(days=1),
    )
    return submission


def check_submission_status(
    session: Session, submission: Submission, *, transport: SubmissionTransport
) -> Submission:
    application = session.get(Application, submission.application_id)
    if application is None:
        raise ValueError("Application not found")

    update = transport.check_status(submission.reference)
    now = datetime.now(UTC)
    submission.status = update.status
    submission.last_checked_at = now
    detail = {
        "reference": submission.reference,
        "status": update.status,
        **(update.detail or {}),
    }
    target = STATUS_TO_STATE.get(update.status)
    if (
        target is not None
        and target != application.state
        and target in ALLOWED_TRANSITIONS.get(application.state, set())
    ):
        transition(
            session,
            application,
            to_state=target,
            actor_id=application.user_id,
            reason="status_check",
            follow_up_at=now + timedelta(days=1),
        )
    else:
        application.follow_up_at = now + timedelta(days=1)
        session.add(
            ApplicationEvent(
                application_id=application.id,
                from_state=application.state,
                to_state=application.state,
                actor_id=application.user_id,
                reason="status_check",
                detail=json.dumps(detail, sort_keys=True),
                created_at=now,
            )
        )
    return submission


def check_due_submissions(
    session: Session, *, transport: SubmissionTransport, now: datetime | None = None
) -> list[Submission]:
    due_at = now or datetime.now(UTC)
    submissions = session.scalars(
        select(Submission)
        .join(Application, Submission.application_id == Application.id)
        .where(Application.follow_up_at <= due_at)
        .order_by(Application.follow_up_at.asc())
    ).all()
    return [check_submission_status(session, item, transport=transport) for item in submissions]
