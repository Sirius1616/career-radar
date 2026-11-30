"""Tailored CV generation and human-review approval API."""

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
from app.models.cv_document import CvDocument
from app.models.job import Job
from app.models.user import User
from app.services.cv import approve_cv, generate_cv

router = APIRouter(tags=["cv"])


class CvOut(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID
    version: int
    content_hash: str
    content: dict[str, Any]
    approved: bool
    approved_at: datetime | None
    created_at: datetime


def _owned_document(
    session: Session, document_id: uuid.UUID, user_id: uuid.UUID
) -> CvDocument:
    document = session.scalar(
        select(CvDocument).where(CvDocument.id == document_id, CvDocument.user_id == user_id)
    )
    if document is None:
        raise HTTPException(status_code=404, detail="CV document not found")
    return document


def _out(document: CvDocument) -> CvOut:
    return CvOut(
        id=document.id,
        job_id=document.job_id,
        version=document.version,
        content_hash=document.content_hash,
        content=json.loads(document.content),
        approved=document.approved,
        approved_at=document.approved_at,
        created_at=document.created_at,
    )


@router.post("/jobs/{job_id}/cv", response_model=CvOut)
def generate(job_id: uuid.UUID, user: User = Depends(get_current_user)) -> CvOut:
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None or job.created_by != user.id:
            raise HTTPException(status_code=404, detail="Job not found")
        return _out(generate_cv(session, job))


@router.get("/jobs/{job_id}/cv", response_model=list[CvOut])
def list_versions(job_id: uuid.UUID, user: User = Depends(get_current_user)) -> list[CvOut]:
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None or job.created_by != user.id:
            raise HTTPException(status_code=404, detail="Job not found")
        documents = session.scalars(
            select(CvDocument)
            .where(CvDocument.user_id == user.id, CvDocument.job_id == job_id)
            .order_by(CvDocument.version.desc())
        ).all()
        return [_out(document) for document in documents]


@router.get("/cv/{document_id}", response_model=CvOut)
def read_document(document_id: uuid.UUID, user: User = Depends(get_current_user)) -> CvOut:
    with session_scope() as session:
        return _out(_owned_document(session, document_id, user.id))


@router.post("/cv/{document_id}/approve", response_model=CvOut)
def approve(document_id: uuid.UUID, user: User = Depends(get_current_user)) -> CvOut:
    with session_scope() as session:
        document = approve_cv(session, document_id, user.id)
        if document is None:
            raise HTTPException(status_code=404, detail="CV document not found")
        return _out(document)
