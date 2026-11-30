"""Submission authorisation, execution and outcome APIs."""

import json
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.auth import get_current_user
from app.db import session_scope
from app.models.application import Submission, SubmissionAuthorization
from app.models.user import User
from app.services.applications import get_application
from app.services.audit import SecurityEventType, client_ip, record_security_event
from app.services.submissions import (
    SubmissionTransport,
    authorize_submission,
    check_submission_status,
    execute_submission,
)

router = APIRouter(tags=["submissions"])


class SubmissionPayload(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)


class AuthorizationOut(BaseModel):
    id: uuid.UUID
    application_id: uuid.UUID
    approved: bool
    used_at: datetime | None
    created_at: datetime


class SubmissionOut(BaseModel):
    id: uuid.UUID
    application_id: uuid.UUID
    authorization_id: uuid.UUID
    reference: str
    status: str
    transport: str
    confirmation: dict[str, Any]
    payload: dict[str, Any]
    submitted_at: datetime
    last_checked_at: datetime | None


def get_submission_transport() -> SubmissionTransport:
    raise HTTPException(status_code=501, detail="No submission transport is configured")


def _authorization_out(item: SubmissionAuthorization) -> AuthorizationOut:
    return AuthorizationOut(
        id=item.id,
        application_id=item.application_id,
        approved=item.approved,
        used_at=item.used_at,
        created_at=item.created_at,
    )


def _submission_out(item: Submission) -> SubmissionOut:
    return SubmissionOut(
        id=item.id,
        application_id=item.application_id,
        authorization_id=item.authorization_id,
        reference=item.reference,
        status=item.status,
        transport=item.transport,
        confirmation=json.loads(item.confirmation),
        payload=json.loads(item.payload),
        submitted_at=item.submitted_at,
        last_checked_at=item.last_checked_at,
    )


@router.post(
    "/applications/{application_id}/submission/authorize", response_model=AuthorizationOut
)
def authorize(
    application_id: uuid.UUID,
    request: SubmissionPayload,
    user: User = Depends(get_current_user),
) -> AuthorizationOut:
    with session_scope() as session:
        application = get_application(session, application_id, user.id)
        if application is None:
            raise HTTPException(status_code=404, detail="Application not found")
        try:
            authorization = authorize_submission(
                session, application, payload=request.payload, user_id=user.id
            )
        except (PermissionError, ValueError) as error:
            status = 403 if isinstance(error, PermissionError) else 400
            raise HTTPException(status_code=status, detail=str(error)) from error
        return _authorization_out(authorization)


@router.post(
    "/applications/{application_id}/submission/execute", response_model=SubmissionOut
)
def execute(
    application_id: uuid.UUID,
    request: SubmissionPayload,
    http_request: Request,
    transport: SubmissionTransport = Depends(get_submission_transport),
    user: User = Depends(get_current_user),
) -> SubmissionOut:
    with session_scope() as session:
        application = get_application(session, application_id, user.id)
        if application is None:
            raise HTTPException(status_code=404, detail="Application not found")
        try:
            submission = execute_submission(
                session,
                application,
                payload=request.payload,
                transport=transport,
                user_id=user.id,
            )
        except PermissionError as error:
            raise HTTPException(status_code=403, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        record_security_event(
            session,
            event_type=SecurityEventType.SUBMISSION_EXECUTED,
            actor_id=user.id,
            subject=str(submission.id),
            detail={
                "application_id": str(application_id),
                "reference": submission.reference,
                "transport": submission.transport,
            },
            ip_address=client_ip(http_request),
        )
        return _submission_out(submission)


@router.get(
    "/applications/{application_id}/submissions", response_model=list[SubmissionOut]
)
def list_submissions(
    application_id: uuid.UUID, user: User = Depends(get_current_user)
) -> list[SubmissionOut]:
    with session_scope() as session:
        application = get_application(session, application_id, user.id)
        if application is None:
            raise HTTPException(status_code=404, detail="Application not found")
        items = session.scalars(
            select(Submission)
            .where(
                Submission.application_id == application_id, Submission.user_id == user.id
            )
            .order_by(Submission.submitted_at.desc())
        ).all()
        return [_submission_out(item) for item in items]


@router.post("/submissions/{submission_id}/status-check", response_model=SubmissionOut)
def status_check(
    submission_id: uuid.UUID,
    transport: SubmissionTransport = Depends(get_submission_transport),
    user: User = Depends(get_current_user),
) -> SubmissionOut:
    with session_scope() as session:
        submission = session.scalar(
            select(Submission).where(
                Submission.id == submission_id, Submission.user_id == user.id
            )
        )
        if submission is None:
            raise HTTPException(status_code=404, detail="Submission not found")
        return _submission_out(check_submission_status(session, submission, transport=transport))
