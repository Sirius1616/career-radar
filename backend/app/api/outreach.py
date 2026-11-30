"""Cover letter and screening-answer APIs with review/confirmation gates."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.db import session_scope
from app.models.job import Job
from app.models.outreach import CoverLetter, SuggestedAnswer
from app.models.user import User
from app.services.outreach import (
    approve_cover_letter,
    confirm_answer,
    generate_cover_letter,
    suggest_answers,
)

router = APIRouter(tags=["outreach"])


class CoverLetterOut(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID
    version: int
    content_hash: str
    content: str
    approved: bool
    approved_at: datetime | None
    created_at: datetime


class AnswerRequest(BaseModel):
    questions: list[str] = Field(min_length=1)


class AnswerOut(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID
    question: str
    answer: str
    sensitive: bool
    requires_confirmation: bool
    confirmed: bool
    confirmed_at: datetime | None


def _owned_job(session: Session, job_id: uuid.UUID, user_id: uuid.UUID) -> Job:
    job = session.get(Job, job_id)
    if job is None or job.created_by != user_id:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


def _letter_out(letter: CoverLetter) -> CoverLetterOut:
    return CoverLetterOut(
        id=letter.id,
        job_id=letter.job_id,
        version=letter.version,
        content_hash=letter.content_hash,
        content=letter.content,
        approved=letter.approved,
        approved_at=letter.approved_at,
        created_at=letter.created_at,
    )


def _answer_out(answer: SuggestedAnswer) -> AnswerOut:
    return AnswerOut(
        id=answer.id,
        job_id=answer.job_id,
        question=answer.question,
        answer=answer.answer,
        sensitive=answer.sensitive,
        requires_confirmation=answer.requires_confirmation,
        confirmed=answer.confirmed,
        confirmed_at=answer.confirmed_at,
    )


@router.post("/jobs/{job_id}/cover-letter", response_model=CoverLetterOut)
def generate_letter(job_id: uuid.UUID, user: User = Depends(get_current_user)) -> CoverLetterOut:
    with session_scope() as session:
        return _letter_out(generate_cover_letter(session, _owned_job(session, job_id, user.id)))


@router.get("/jobs/{job_id}/cover-letter", response_model=list[CoverLetterOut])
def list_letters(job_id: uuid.UUID, user: User = Depends(get_current_user)) -> list[CoverLetterOut]:
    with session_scope() as session:
        _owned_job(session, job_id, user.id)
        letters = session.scalars(
            select(CoverLetter)
            .where(CoverLetter.user_id == user.id, CoverLetter.job_id == job_id)
            .order_by(CoverLetter.version.desc())
        ).all()
        return [_letter_out(letter) for letter in letters]


@router.post("/cover-letters/{letter_id}/approve", response_model=CoverLetterOut)
def approve_letter(letter_id: uuid.UUID, user: User = Depends(get_current_user)) -> CoverLetterOut:
    with session_scope() as session:
        letter = approve_cover_letter(session, letter_id, user.id)
        if letter is None:
            raise HTTPException(status_code=404, detail="Cover letter not found")
        return _letter_out(letter)


@router.post("/jobs/{job_id}/answers/suggest", response_model=list[AnswerOut])
def suggest(
    job_id: uuid.UUID, payload: AnswerRequest, user: User = Depends(get_current_user)
) -> list[AnswerOut]:
    with session_scope() as session:
        job = _owned_job(session, job_id, user.id)
        return [
            _answer_out(answer)
            for answer in suggest_answers(session, job, payload.questions)
        ]


@router.get("/answers/{answer_id}", response_model=AnswerOut)
def read_answer(answer_id: uuid.UUID, user: User = Depends(get_current_user)) -> AnswerOut:
    with session_scope() as session:
        answer = session.scalar(
            select(SuggestedAnswer).where(
                SuggestedAnswer.id == answer_id, SuggestedAnswer.user_id == user.id
            )
        )
        if answer is None:
            raise HTTPException(status_code=404, detail="Answer not found")
        return _answer_out(answer)


@router.post("/answers/{answer_id}/confirm", response_model=AnswerOut)
def confirm(answer_id: uuid.UUID, user: User = Depends(get_current_user)) -> AnswerOut:
    with session_scope() as session:
        answer = confirm_answer(session, answer_id, user.id)
        if answer is None:
            raise HTTPException(status_code=404, detail="Answer not found")
        return _answer_out(answer)
