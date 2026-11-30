"""Reviewable ATS form-draft generation API."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.auth import get_current_user
from app.db import session_scope
from app.models.user import User
from app.services.applications import get_application
from app.services.form_population import FormDraft, can_submit_draft, populate_form

router = APIRouter(tags=["form-population"])


class FormDraftRequest(BaseModel):
    html: str = Field(max_length=200000)
    source_url: str


class FormFieldOut(BaseModel):
    name: str
    label: str
    type: str
    required: bool
    value: str | None
    status: str
    provenance: dict[str, Any]


class FormDraftOut(BaseModel):
    platform: str
    status: str
    source_url: str
    submission_blocked: bool
    can_submit: bool
    fields: list[FormFieldOut]


def _out(draft: FormDraft) -> FormDraftOut:
    return FormDraftOut(
        platform=draft.platform,
        status=draft.status,
        source_url=draft.source_url,
        submission_blocked=draft.submission_blocked,
        can_submit=can_submit_draft(draft),
        fields=[FormFieldOut(**item) for item in draft.fields],
    )


@router.post("/applications/{application_id}/form-draft", response_model=FormDraftOut)
def build_form_draft(
    application_id: uuid.UUID,
    payload: FormDraftRequest,
    user: User = Depends(get_current_user),
) -> FormDraftOut:
    with session_scope() as session:
        application = get_application(session, application_id, user.id)
        if application is None:
            raise HTTPException(status_code=404, detail="Application not found")
        return _out(
            populate_form(
                session,
                application,
                html=payload.html,
                source_url=payload.source_url,
            )
        )
