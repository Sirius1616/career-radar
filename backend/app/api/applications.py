"""Application record and workflow transition API."""

import json
import uuid
from datetime import datetime
from typing import Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.auth import get_current_user
from app.db import session_scope
from app.models.application import Application, ApplicationEvent
from app.models.job import Job
from app.models.user import User
from app.services.applications import (
    create_application,
    events_for,
    get_application,
    transition,
)

router = APIRouter(tags=["applications"])

State = Literal["draft", "ready", "submitted", "interview", "offer", "rejected", "withdrawn"]


class ApplicationCreate(BaseModel):
    job_id: uuid.UUID
    cv_document_id: uuid.UUID | None = None
    cover_letter_id: uuid.UUID | None = None
    answers: dict[str, str] = Field(default_factory=dict)


class TransitionRequest(BaseModel):
    to_state: State
    reason: str | None = None
    submission_confirmation: dict[str, Any] | None = None
    follow_up_at: datetime | None = None


class EventOut(BaseModel):
    id: uuid.UUID
    from_state: str | None
    to_state: str
    actor_id: uuid.UUID
    reason: str | None
    created_at: datetime


class ApplicationOut(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID
    state: State
    cv_document_id: uuid.UUID | None
    cover_letter_id: uuid.UUID | None
    answers: dict[str, str]
    submission_confirmation: dict[str, Any] | None
    follow_up_at: datetime | None
    created_at: datetime
    events: list[EventOut]


def _out(application: Application, events: list[ApplicationEvent]) -> ApplicationOut:
    return ApplicationOut(
        id=application.id,
        job_id=application.job_id,
        state=cast(State, application.state),
        cv_document_id=application.cv_document_id,
        cover_letter_id=application.cover_letter_id,
        answers=json.loads(application.answers),
        submission_confirmation=(
            json.loads(application.submission_confirmation)
            if application.submission_confirmation
            else None
        ),
        follow_up_at=application.follow_up_at,
        created_at=application.created_at,
        events=[
            EventOut(
                id=event.id,
                from_state=event.from_state,
                to_state=event.to_state,
                actor_id=event.actor_id,
                reason=event.reason,
                created_at=event.created_at,
            )
            for event in events
        ],
    )


@router.post("/applications", response_model=ApplicationOut)
def create(payload: ApplicationCreate, user: User = Depends(get_current_user)) -> ApplicationOut:
    with session_scope() as session:
        job = session.get(Job, payload.job_id)
        if job is None or job.created_by != user.id:
            raise HTTPException(status_code=404, detail="Job not found")
        try:
            application = create_application(
                session,
                job,
                cv_document_id=payload.cv_document_id,
                cover_letter_id=payload.cover_letter_id,
                answers=payload.answers,
            )
        except ValueError as error:
            status = 409 if "already exists" in str(error) else 400
            raise HTTPException(status_code=status, detail=str(error)) from error
        return _out(application, events_for(session, application.id))


@router.get("/applications", response_model=list[ApplicationOut])
def list_applications(user: User = Depends(get_current_user)) -> list[ApplicationOut]:
    with session_scope() as session:
        applications = session.scalars(
            select(Application)
            .where(Application.user_id == user.id)
            .order_by(Application.created_at.desc())
        ).all()
        return [
            _out(application, events_for(session, application.id))
            for application in applications
        ]


@router.get("/applications/{application_id}", response_model=ApplicationOut)
def read_application(
    application_id: uuid.UUID, user: User = Depends(get_current_user)
) -> ApplicationOut:
    with session_scope() as session:
        application = get_application(session, application_id, user.id)
        if application is None:
            raise HTTPException(status_code=404, detail="Application not found")
        return _out(application, events_for(session, application.id))


@router.post("/applications/{application_id}/transition", response_model=ApplicationOut)
def apply_transition(
    application_id: uuid.UUID,
    payload: TransitionRequest,
    user: User = Depends(get_current_user),
) -> ApplicationOut:
    with session_scope() as session:
        application = get_application(session, application_id, user.id)
        if application is None:
            raise HTTPException(status_code=404, detail="Application not found")
        try:
            transition(
                session,
                application,
                to_state=payload.to_state,
                actor_id=user.id,
                reason=payload.reason,
                submission_confirmation=payload.submission_confirmation,
                follow_up_at=payload.follow_up_at,
            )
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        return _out(application, events_for(session, application.id))
