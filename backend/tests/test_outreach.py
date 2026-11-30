"""Cover letter caching/review and sensitive-answer tests (issue #52)."""

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.ai import gateway
from app.main import create_app
from app.models.ai import AiUsageLog
from app.models.analysis import JobAnalysis
from app.models.employer import Employer
from app.models.job import Job
from app.models.outreach import CoverLetter, SuggestedAnswer
from app.models.profile import Experience, Profile, Skill
from app.models.user import User
from app.security import create_access_token, hash_password
from app.services.outreach import get_approved_cover_letter, get_submittable_answer

PASSWORD = "correct-horse-battery"


@pytest.fixture(scope="session")
def app(engine) -> Iterator[TestClient]:
    yield TestClient(create_app())


class FakeCaller:
    def __init__(self, responses: list[str] | None = None) -> None:
        self.calls: list[str] = []
        self.responses = responses or []

    def create(
        self, model: str, max_tokens: int, prompt: str, *, system: str | None = None
    ) -> tuple[str, int, int]:
        self.calls.append(prompt)
        text = self.responses.pop(0) if self.responses else "{}"
        return text, 100, 50


@pytest.fixture(autouse=True)
def fake_caller() -> Iterator[FakeCaller]:
    caller = FakeCaller()
    gateway.set_caller(caller)  # type: ignore[arg-type]
    yield caller
    gateway.set_caller(None)


def _session():
    from app.db import session_scope

    return session_scope()


def _headers(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(uuid.UUID(user_id))}"}


def _seed(email: str) -> tuple[str, str, str]:
    with _session() as session:
        user = User(email=email, password_hash=hash_password(PASSWORD))
        session.add(user)
        session.flush()
        profile = Profile(user_id=user.id, professional_summary="Verified engineer")
        session.add(profile)
        session.flush()
        skill = Skill(profile_id=profile.id, name="Python", category="language")
        session.add(skill)
        session.add(
            Experience(
                profile_id=profile.id,
                employer="Verified Corp",
                title="Engineer",
                start_date=date(2022, 1, 1),
            )
        )
        employer = Employer(
            created_by=user.id,
            name="Example",
            career_url=f"https://example.com/{email}",
            normalized_url=f"https://example.com/{email}",
            ats_provider=None,
        )
        session.add(employer)
        session.flush()
        job = Job(
            employer_id=employer.id,
            created_by=user.id,
            title="Backend Engineer",
            source_url=f"https://example.com/{email}/job",
            dedupe_key=f"outreach-{email}",
            published_at=datetime.now(UTC) - timedelta(days=1),
            first_seen_at=datetime.now(UTC),
            last_seen_at=datetime.now(UTC),
            status="analysed",
            location="London, UK",
            description="Python role",
            description_format="text",
            feed_metadata="{}",
        )
        session.add(job)
        session.flush()
        session.add(
            JobAnalysis(
                job_id=job.id,
                created_by=user.id,
                content_hash="analysis",
                verified_fields="{}",
                structured_analysis=json.dumps(
                    {"ai_derived": True, "analysis": {"mandatory_skills": ["Python"]}}
                ),
                analysed_at=datetime.now(UTC),
                analysis_failed=False,
            )
        )
        session.flush()
        return str(user.id), str(job.id), str(skill.id)


def _selection(skill_id: str) -> str:
    return json.dumps({"skill_ids": [skill_id, "Invented Skill"]})


def test_cover_letter_cached_by_hash_and_versioned(app, fake_caller) -> None:
    user_id, job_id, skill_id = _seed("letter-cache@example.com")
    fake_caller.responses = [_selection(skill_id), _selection(skill_id), _selection(skill_id)]

    first = app.post(f"/jobs/{job_id}/cover-letter", headers=_headers(user_id))
    second = app.post(f"/jobs/{job_id}/cover-letter", headers=_headers(user_id))

    assert first.json()["version"] == 1
    assert second.json()["id"] == first.json()["id"]
    assert len(fake_caller.calls) == 1
    with _session() as session:
        tokens = session.scalar(
            select(func.coalesce(func.sum(AiUsageLog.input_tokens), 0)).where(
                AiUsageLog.task_type == "cover_letter"
            )
        )
    assert int(tokens or 0) == 100

    app.put(
        "/profile",
        headers=_headers(user_id),
        json={
            "professional_summary": "Updated verified engineer",
            "skills": [],
            "experiences": [],
            "education": [],
            "projects": [],
            "certifications": [],
            "achievements": [],
        },
    )
    third = app.post(f"/jobs/{job_id}/cover-letter", headers=_headers(user_id)).json()
    assert third["version"] == 2
    assert third["content_hash"] != first.json()["content_hash"]


def test_cover_letter_uses_only_verified_profile_facts(app, fake_caller) -> None:
    user_id, job_id, skill_id = _seed("letter-facts@example.com")
    fake_caller.responses = [_selection(skill_id)]

    letter = app.post(f"/jobs/{job_id}/cover-letter", headers=_headers(user_id)).json()

    assert "Invented Skill" not in letter["content"]
    assert "Verified engineer" in letter["content"]
    assert "Python" in letter["content"]
    assert letter["approved"] is False
    with _session() as session:
        assert (
            get_approved_cover_letter(session, uuid.UUID(letter["id"]), uuid.UUID(user_id))
            is None
        )


def test_sensitive_answers_require_confirmation_before_submission(app) -> None:
    user_id, job_id, _ = _seed("answers-sensitive@example.com")
    response = app.post(
        f"/jobs/{job_id}/answers/suggest",
        headers=_headers(user_id),
        json={
            "questions": [
                "Do you have legal work authorisation in the UK?",
                "What are your salary expectations?",
                "Which projects have you built?",
            ]
        },
    )
    answers = response.json()
    legal, salary, project = answers

    assert legal["sensitive"] is True
    assert legal["requires_confirmation"] is True
    assert legal["confirmed"] is False
    assert salary["sensitive"] is True
    assert salary["requires_confirmation"] is True
    assert project["sensitive"] is False
    assert project["requires_confirmation"] is False
    assert project["confirmed"] is True

    with _session() as session:
        assert get_submittable_answer(session, uuid.UUID(legal["id"]), uuid.UUID(user_id)) is None
        assert (
            get_submittable_answer(session, uuid.UUID(project["id"]), uuid.UUID(user_id))
            is not None
        )

    confirmed = app.post(
        f"/answers/{legal['id']}/confirm", headers=_headers(user_id)
    ).json()
    assert confirmed["confirmed"] is True
    with _session() as session:
        assert (
            get_submittable_answer(session, uuid.UUID(legal["id"]), uuid.UUID(user_id))
            is not None
        )


def test_suggesting_same_questions_twice_is_idempotent(app) -> None:
    user_id, job_id, _ = _seed("answers-idempotent@example.com")
    payload = {"questions": ["Which projects have you built?", "Do you need visa sponsorship?"]}

    first = app.post(
        f"/jobs/{job_id}/answers/suggest", headers=_headers(user_id), json=payload
    ).json()
    second = app.post(
        f"/jobs/{job_id}/answers/suggest", headers=_headers(user_id), json=payload
    ).json()

    assert [item["id"] for item in first] == [item["id"] for item in second]
    with _session() as session:
        count = session.scalar(
            select(func.count())
            .select_from(SuggestedAnswer)
            .where(SuggestedAnswer.user_id == uuid.UUID(user_id))
        )
    assert int(count or 0) == 2


def test_outreach_routes_require_ownership(app, fake_caller) -> None:
    owner_id, job_id, skill_id = _seed("outreach-owner@example.com")
    other_id, _, _ = _seed("outreach-other@example.com")
    fake_caller.responses = [_selection(skill_id)]
    letter_id = app.post(
        f"/jobs/{job_id}/cover-letter", headers=_headers(owner_id)
    ).json()["id"]
    answer_id = app.post(
        f"/jobs/{job_id}/answers/suggest",
        headers=_headers(owner_id),
        json={"questions": ["What are your salary expectations?"]},
    ).json()[0]["id"]

    assert (
        app.post(f"/cover-letters/{letter_id}/approve", headers=_headers(other_id)).status_code
        == 404
    )
    assert (
        app.post(f"/answers/{answer_id}/confirm", headers=_headers(other_id)).status_code == 404
    )
    with _session() as session:
        assert (
            session.scalar(
                select(CoverLetter).where(CoverLetter.id == uuid.UUID(letter_id))
            )
            is not None
        )
