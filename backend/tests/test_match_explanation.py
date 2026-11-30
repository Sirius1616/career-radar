"""Match explanation and recompute-on-change tests (issue #48)."""

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.db import session_scope
from app.main import create_app
from app.models.analysis import JobAnalysis
from app.models.employer import Employer
from app.models.job import Job
from app.models.preferences import JobPreferences
from app.models.profile import Education, Experience, Profile, Project, Skill
from app.models.sponsorship import SponsorshipClass, SponsorshipClassification
from app.models.user import User
from app.security import create_access_token, hash_password

PASSWORD = "correct-horse-battery"


@pytest.fixture(scope="session")
def app(engine) -> Iterator[TestClient]:
    yield TestClient(create_app())


def _headers(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(uuid.UUID(user_id))}"}


def _seed(
    email: str, *, min_salary: int = 50000, skills: tuple[str, ...] = ("Python", "FastAPI")
) -> tuple[str, str, uuid.UUID]:
    with session_scope() as session:
        user = User(email=email, password_hash=hash_password(PASSWORD))
        session.add(user)
        session.flush()
        profile = Profile(user_id=user.id, professional_summary="Backend developer")
        session.add(profile)
        session.flush()
        for name in skills:
            session.add(Skill(profile_id=profile.id, name=name, category="skill"))
        session.add(
            Experience(
                profile_id=profile.id,
                employer="Previous",
                title="Senior Software Engineer",
                start_date=date(2022, 1, 1),
            )
        )
        session.add(Project(profile_id=profile.id, name="Payments API", description="Python"))
        session.add(
            Education(
                profile_id=profile.id,
                institution="University",
                qualification="BSc Computer Science",
            )
        )
        session.add(
            JobPreferences(
                user_id=user.id,
                job_titles="Backend Engineer",
                required_skills=None,
                min_experience_years=2,
                countries="UK",
                remote_ok=True,
                hybrid_ok=True,
                onsite_ok=True,
                visa_sponsorship="not_required",
                min_salary=min_salary,
                employment_type="full_time",
                max_posting_age_days=30,
            )
        )
        employer = Employer(
            created_by=user.id,
            name="E",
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
            source_url=f"https://example.com/jobs/{email}",
            dedupe_key=f"explain-{email}",
            published_at=datetime.now(UTC) - timedelta(days=2),
            first_seen_at=datetime.now(UTC),
            last_seen_at=datetime.now(UTC),
            status="analysed",
            location="London, UK",
            description="Remote full-time role. Salary £60,000 per year. Python and FastAPI.",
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
                verified_fields=json.dumps(
                    {"salary_text": {"value": "£60,000 per year", "source": "pattern"}}
                ),
                structured_analysis=json.dumps(
                    {
                        "ai_derived": True,
                        "analysis": {
                            "mandatory_skills": ["Python", "FastAPI"],
                            "optional_skills": [],
                            "qualifications": ["Bachelor in Computer Science"],
                        },
                    }
                ),
                analysed_at=datetime.now(UTC),
                analysis_failed=False,
            )
        )
        session.add(
            SponsorshipClassification(
                job_id=job.id,
                created_by=user.id,
                content_hash="sponsorship",
                classification=SponsorshipClass.EXPLICITLY_AVAILABLE.value,
                confidence=0.9,
                evidence="[]",
                source_urls=json.dumps([job.source_url]),
                verified_at=datetime.now(UTC),
                classification_failed=False,
            )
        )
        session.flush()
        return str(user.id), str(job.id), employer.id


def _category(body: dict, name: str) -> dict:
    return next(item for item in body["categories"] if item["name"] == name)


def test_explanation_uses_stored_breakdown_without_rescoring(app) -> None:
    user_id, job_id, _ = _seed("ex-alice@example.com")
    scored = app.post(f"/jobs/{job_id}/match", headers=_headers(user_id)).json()

    with patch("app.api.matching.score_job") as rescore:
        explanation = app.get(
            f"/jobs/{job_id}/match/explanation", headers=_headers(user_id)
        )

    rescore.assert_not_called()
    body = explanation.json()
    assert body["stored_at_match_time"] is True
    assert body["scored_at"] == scored["scored_at"]
    assert {item["name"]: item["score"] for item in body["categories"]} == {
        name: entry["score"] for name, entry in scored["breakdown"].items()
    }
    assert _category(body, "skills")["max_score"] == 24


def test_preference_change_recomputes_match(app) -> None:
    user_id, job_id, _ = _seed("ex-bob@example.com")
    before = app.post(f"/jobs/{job_id}/match", headers=_headers(user_id)).json()
    before_preferences = before["breakdown"]["preferences"]["score"]

    response = app.put(
        "/preferences",
        headers=_headers(user_id),
        json={
            "job_titles": ["Backend Engineer"],
            "required_skills": [],
            "min_experience_years": 2,
            "countries": ["UK"],
            "cities": [],
            "remote_ok": True,
            "hybrid_ok": True,
            "onsite_ok": True,
            "relocation_ok": False,
            "visa_sponsorship": "not_required",
            "min_salary": 500000,
            "employment_type": "full_time",
            "max_posting_age_days": 30,
            "min_match_score": None,
            "lookback_window": None,
            "lookback_from": None,
            "lookback_to": None,
        },
    )
    assert response.status_code == 200, response.text

    after = app.get(
        f"/jobs/{job_id}/match/explanation", headers=_headers(user_id)
    ).json()
    assert _category(after, "preferences")["score"] < before_preferences


def test_profile_change_recomputes_match(app) -> None:
    user_id, job_id, _ = _seed("ex-carol@example.com")
    before = app.post(f"/jobs/{job_id}/match", headers=_headers(user_id)).json()
    assert before["has_disqualifier"] is False

    response = app.put(
        "/profile",
        headers=_headers(user_id),
        json={
            "skills": [],
            "experiences": [],
            "education": [],
            "projects": [],
            "certifications": [],
            "achievements": [],
        },
    )
    assert response.status_code == 200, response.text

    after = app.get(
        f"/jobs/{job_id}/match/explanation", headers=_headers(user_id)
    ).json()
    assert any(
        item["code"] == "mandatory_skill_missing" for item in after["disqualifiers"]
    )
    assert after["has_disqualifier"] is True


def test_manual_recompute_scores_all_user_jobs(app) -> None:
    user_id, job_id, employer_id = _seed("ex-dave@example.com")
    with session_scope() as session:
        session.add(
            Job(
                employer_id=employer_id,
                created_by=uuid.UUID(user_id),
                title="Backend Engineer",
                source_url="https://example.com/jobs/ex-dave-2",
                dedupe_key="explain-ex-dave-2",
                first_seen_at=datetime.now(UTC),
                last_seen_at=datetime.now(UTC),
                status="new",
                location="London, UK",
                description="Full-time role with Python.",
                description_format="text",
                feed_metadata="{}",
            )
        )

    response = app.post("/matches/recompute", headers=_headers(user_id))
    assert response.json()["recomputed"] == 2
    assert (
        app.get(f"/jobs/{job_id}/match/explanation", headers=_headers(user_id)).status_code
        == 200
    )


def test_explanation_requires_ownership(app) -> None:
    _, job_id, _ = _seed("ex-eve@example.com")
    other_id, _, _ = _seed("ex-other@example.com")

    assert (
        app.get(
            f"/jobs/{job_id}/match/explanation", headers=_headers(other_id)
        ).status_code
        == 404
    )
    assert (
        app.get(f"/jobs/{job_id}/match/explanation").status_code in {401, 403}
    )
