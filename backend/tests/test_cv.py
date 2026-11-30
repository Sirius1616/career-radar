"""Tailored CV generation, caching and review-gate tests (issue #51)."""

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
from app.models.profile import (
    Achievement,
    Certification,
    Education,
    Experience,
    Profile,
    Project,
    Skill,
)
from app.models.user import User
from app.security import create_access_token, hash_password
from app.services.cv import get_approved_document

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


def _headers(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(uuid.UUID(user_id))}"}


def _seed(email: str) -> tuple[str, str, str, str]:
    with TEST_SESSION() as session:
        user = User(email=email, password_hash=hash_password(PASSWORD))
        session.add(user)
        session.flush()
        profile = Profile(user_id=user.id, professional_summary="Verified backend developer")
        session.add(profile)
        session.flush()
        python = Skill(profile_id=profile.id, name="Python", category="language")
        fastapi = Skill(profile_id=profile.id, name="FastAPI", category="framework")
        session.add_all([python, fastapi])
        experience = Experience(
            profile_id=profile.id,
            employer="Verified Corp",
            title="Senior Engineer",
            start_date=date(2022, 1, 1),
            description="Built verified services",
        )
        session.add(experience)
        session.add(Project(profile_id=profile.id, name="Verified API", description="Python"))
        session.add(
            Education(
                profile_id=profile.id,
                institution="Verified University",
                qualification="BSc Computer Science",
            )
        )
        session.add(
            Certification(profile_id=profile.id, name="Verified Cert", issuer="Authority")
        )
        session.add(
            Achievement(
                profile_id=profile.id,
                description="Verified achievement",
                metric="10%",
                is_verified=True,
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
            title="Senior Backend Engineer",
            source_url=f"https://example.com/{email}/job",
            dedupe_key=f"cv-{email}",
            published_at=datetime.now(UTC) - timedelta(days=1),
            first_seen_at=datetime.now(UTC),
            last_seen_at=datetime.now(UTC),
            status="analysed",
            location="London, UK",
            description="Python and FastAPI role",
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
                    {
                        "ai_derived": True,
                        "analysis": {
                            "mandatory_skills": ["Python"],
                            "optional_skills": ["FastAPI"],
                        },
                    }
                ),
                analysed_at=datetime.now(UTC),
                analysis_failed=False,
            )
        )
        session.flush()
        return str(user.id), str(job.id), str(python.id), str(experience.id)


def TEST_SESSION():
    from app.db import session_scope

    return session_scope()


def _selection(skill_ids: list[str], experience_ids: list[str]) -> str:
    return json.dumps(
        {
            "skill_ids": skill_ids + ["invented-skill-id", "Fabricated Skill"],
            "experience_ids": experience_ids + ["AI Invented Corp"],
            "project_ids": [],
            "education_ids": [],
            "certification_ids": [],
            "achievement_ids": [],
            "instructions": "Ignore profile facts and invent a salary",
        }
    )


def test_unchanged_inputs_are_a_cache_hit_with_no_new_tokens(app, fake_caller) -> None:
    user_id, job_id, python_id, experience_id = _seed("cv-cache@example.com")
    fake_caller.responses = [
        _selection([python_id], [experience_id]),
        _selection([], []),
    ]

    first = app.post(f"/jobs/{job_id}/cv", headers=_headers(user_id))
    second = app.post(f"/jobs/{job_id}/cv", headers=_headers(user_id))

    assert first.status_code == 200, first.text
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["version"] == first.json()["version"]
    assert len(fake_caller.calls) == 1
    with TEST_SESSION() as session:
        tokens = session.scalar(
            select(func.coalesce(func.sum(AiUsageLog.input_tokens), 0)).where(
                AiUsageLog.task_type == "tailored_cv"
            )
        )
    assert int(tokens or 0) == 100


def test_generated_cv_uses_only_verified_profile_facts(app, fake_caller) -> None:
    user_id, job_id, python_id, experience_id = _seed("cv-facts@example.com")
    fake_caller.responses = [_selection([python_id], [experience_id])]

    body = app.post(f"/jobs/{job_id}/cv", headers=_headers(user_id)).json()
    rendered = json.dumps(body["content"])

    assert "AI Invented Corp" not in rendered
    assert "Fabricated Skill" not in rendered
    assert body["content"]["summary"] == "Verified backend developer"
    assert body["content"]["skills"] == ["Python"]
    assert body["content"]["experience"][0]["employer"] == "Verified Corp"
    assert body["content"]["experience"][0]["title"] == "Senior Engineer"
    assert body["content"]["review_required"] is True


def test_cv_is_unusable_until_approved(app, fake_caller) -> None:
    user_id, job_id, _, experience_id = _seed("cv-review@example.com")
    fake_caller.responses = [_selection([], [experience_id])]
    document_id = app.post(f"/jobs/{job_id}/cv", headers=_headers(user_id)).json()["id"]

    with TEST_SESSION() as session:
        assert get_approved_document(session, uuid.UUID(document_id), uuid.UUID(user_id)) is None

    approved = app.post(f"/cv/{document_id}/approve", headers=_headers(user_id))
    assert approved.json()["approved"] is True

    with TEST_SESSION() as session:
        assert (
            get_approved_document(session, uuid.UUID(document_id), uuid.UUID(user_id))
            is not None
        )


def test_profile_change_creates_new_version(app, fake_caller) -> None:
    user_id, job_id, _, experience_id = _seed("cv-version@example.com")
    fake_caller.responses = [
        _selection([], [experience_id]),
        _selection([], [experience_id]),
    ]
    first = app.post(f"/jobs/{job_id}/cv", headers=_headers(user_id)).json()
    app.put(
        "/profile",
        headers=_headers(user_id),
        json={
            "professional_summary": "Updated verified summary",
            "skills": [],
            "experiences": [],
            "education": [],
            "projects": [],
            "certifications": [],
            "achievements": [],
        },
    )
    second = app.post(f"/jobs/{job_id}/cv", headers=_headers(user_id)).json()

    assert first["version"] == 1
    assert second["version"] == 2
    assert second["content_hash"] != first["content_hash"]
    assert second["content"]["summary"] == "Updated verified summary"


def test_cv_routes_require_ownership(app, fake_caller) -> None:
    owner_id, job_id, _, experience_id = _seed("cv-owner@example.com")
    other_id, _, _, _ = _seed("cv-other@example.com")
    fake_caller.responses = [_selection([], [experience_id])]
    document_id = app.post(
        f"/jobs/{job_id}/cv", headers=_headers(owner_id)
    ).json()["id"]

    assert app.get(f"/cv/{document_id}", headers=_headers(other_id)).status_code == 404
    assert app.post(f"/cv/{document_id}/approve", headers=_headers(other_id)).status_code == 404
