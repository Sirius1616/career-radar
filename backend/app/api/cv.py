"""Tailored CV generation and human-review approval API."""

import json
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.config import get_settings
from app.db import session_scope
from app.models.cv_document import CvDocument
from app.models.cv_upload import UploadedCvDocument
from app.models.job import Job
from app.models.user import User
from app.services import cv_uploads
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


class UploadedCvOut(BaseModel):
    id: uuid.UUID
    version: int
    original_filename: str
    content_type: str
    size_bytes: int
    sha256: str
    extracted_text: str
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


def _owned_upload(
    session: Session, document_id: uuid.UUID, user_id: uuid.UUID
) -> UploadedCvDocument:
    document = session.scalar(
        select(UploadedCvDocument).where(
            UploadedCvDocument.id == document_id, UploadedCvDocument.user_id == user_id
        )
    )
    if document is None:
        raise HTTPException(status_code=404, detail="Uploaded CV document not found")
    return document


def _upload_out(document: UploadedCvDocument) -> UploadedCvOut:
    return UploadedCvOut(
        id=document.id,
        version=document.version,
        original_filename=document.original_filename,
        content_type=document.content_type,
        size_bytes=document.size_bytes,
        sha256=document.sha256,
        extracted_text=document.extracted_text,
        created_at=document.created_at,
    )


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


@router.post("/cv/documents", response_model=UploadedCvOut, status_code=201)
async def upload_cv_document(
    file: UploadFile = File(...), user: User = Depends(get_current_user)
) -> UploadedCvOut:
    try:
        with session_scope() as session:
            document = await cv_uploads.store_upload(session, user.id, file, get_settings())
            return _upload_out(document)
    except cv_uploads.CvUploadError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/cv/documents", response_model=list[UploadedCvOut])
def list_uploaded_documents(user: User = Depends(get_current_user)) -> list[UploadedCvOut]:
    with session_scope() as session:
        documents = session.scalars(
            select(UploadedCvDocument)
            .where(UploadedCvDocument.user_id == user.id)
            .order_by(UploadedCvDocument.version.desc())
        ).all()
        return [_upload_out(document) for document in documents]


@router.get("/cv/documents/{document_id}/download")
def download_uploaded_document(
    document_id: uuid.UUID, user: User = Depends(get_current_user)
) -> FileResponse:
    settings = get_settings()
    with session_scope() as session:
        document = _owned_upload(session, document_id, user.id)
        try:
            path = cv_uploads.document_path(document, settings)
        except cv_uploads.CvUploadError as exc:
            raise HTTPException(status_code=404, detail="Uploaded CV file not found") from exc
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Uploaded CV file not found")
        return FileResponse(
            path, filename=document.original_filename, media_type=document.content_type
        )


@router.get("/cv/documents/{document_id}", response_model=UploadedCvOut)
def read_uploaded_document(
    document_id: uuid.UUID, user: User = Depends(get_current_user)
) -> UploadedCvOut:
    with session_scope() as session:
        return _upload_out(_owned_upload(session, document_id, user.id))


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
