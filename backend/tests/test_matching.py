"""Matching engine acceptance tests (issue #47): table-driven and AI-free."""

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
from app.services import matching

PASSWORD = "correct-horse-battery"


@pytest.fixture(scope="session")
def app(engine) -> Iterator[TestClient]:
    yield TestClient(create_app())


def _headers(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(uuid.UUID(user_id))}"}


def _seed(
    email: str,
    *,
    title: str = "Senior Backend Engineer",
    location: str = "London, UK",
    description: str | None = None,
    mandatory: list[str] | None = None,
    optional: list[str] | None = None,
    qualifications: list[str] | None = None,
    stance: SponsorshipClass = SponsorshipClass.EXPLICITLY_AVAILABLE,
    required_skills: str | None = None,
    visa_sponsorship: str | None = "not_required",
    job_titles: str = "Backend Engineer",
    countries: str = "UK, United Kingdom",
) -> tuple[str, str]:
    if description is None:
        description = (
            "Remote full-time role. Salary £60,000 per year. "
            "Work with Python, FastAPI and PostgreSQL."
        )
    verified = {"salary_text": {"value": "£60,000 per year", "source": "pattern"}}
    structured = {
        "mandatory_skills": mandatory if mandatory is not None else ["Python", "FastAPI"],
        "optional_skills": optional if optional is not None else ["PostgreSQL"],
        "qualifications": qualifications
        if qualifications is not None
        else ["Bachelor in Computer Science"],
    }
    with session_scope() as session:
        user = User(email=email, password_hash=hash_password(PASSWORD))
        session.add(user)
        session.flush()
        profile = Profile(user_id=user.id, professional_summary="Backend developer")
        session.add(profile)
        session.flush()
        for name in ("Python", "FastAPI", "PostgreSQL"):
            session.add(Skill(profile_id=profile.id, name=name, category="skill"))
        session.add(
            Experience(
                profile_id=profile.id,
                employer="Previous",
                title="Senior Software Engineer",
                start_date=date(2022, 1, 1),
                end_date=None,
            )
        )
        session.add(
            Project(
                profile_id=profile.id,
                name="Payments API",
                description="Built with Python and FastAPI",
            )
        )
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
                job_titles=job_titles,
                countries=countries,
                required_skills=required_skills,
                min_experience_years=2,
                remote_ok=True,
                hybrid_ok=True,
                onsite_ok=True,
                relocation_ok=False,
                visa_sponsorship=visa_sponsorship,
                min_salary=50000,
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
            title=title,
            source_url=f"https://example.com/jobs/{email}",
            dedupe_key=f"match-{email}",
            published_at=datetime.now(UTC) - timedelta(days=2),
            first_seen_at=datetime.now(UTC),
            last_seen_at=datetime.now(UTC),
            status="analysed",
            location=location,
            description=description,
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
                verified_fields=json.dumps(verified),
                structured_analysis=json.dumps({"ai_derived": True, "analysis": structured}),
                analysed_at=datetime.now(UTC),
                analysis_failed=False,
            )
        )
        session.add(
            SponsorshipClassification(
                job_id=job.id,
                created_by=user.id,
                content_hash="sponsorship",
                classification=stance.value,
                confidence=0.9,
                evidence="[]",
                source_urls=json.dumps([job.source_url]),
                verified_at=datetime.now(UTC),
                classification_failed=False,
            )
        )
        session.flush()
        return str(user.id), str(job.id)


def _score(app, email: str, **kwargs):
    user_id, job_id = _seed(email, **kwargs)
    response = app.post(f"/jobs/{job_id}/match", headers=_headers(user_id))
    assert response.status_code == 200, response.text
    return user_id, job_id, response.json()


def test_expected_breakdown_for_fixture_profile(app) -> None:
    _, _, body = _score(app, "ma-alice@example.com")

    assert body["score"] == 94
    assert sum(item["score"] for item in body["breakdown"].values()) == 94
    assert body["breakdown"]["skills"]["score"] == 24
    assert body["breakdown"]["experience"]["score"] == 14
    assert body["breakdown"]["title_relevance"]["score"] == 14
    assert body["breakdown"]["location"]["score"] == 10
    assert body["breakdown"]["work_arrangement"]["score"] == 5
    assert body["breakdown"]["preferences"]["score"] == 5
    assert body["has_disqualifier"] is False
    assert body["disqualifiers"] == []
    assert body["display_score"] == 94


def test_core_path_is_ai_free_and_cached(app) -> None:
    user_id, job_id, first = _score(app, "ma-bob@example.com")
    with patch("app.ai.gateway.complete") as complete:
        cached = app.post(f"/jobs/{job_id}/match", headers=_headers(user_id))

    complete.assert_not_called()
    assert cached.json()["scored_at"] == first["scored_at"]

    with patch.dict(matching.WEIGHTS, {"skills": 10}):
        unchanged = app.post(f"/jobs/{job_id}/match", headers=_headers(user_id))
        forced = app.post(
            f"/jobs/{job_id}/match", headers=_headers(user_id), params={"force": "true"}
        )
    assert unchanged.json()["score"] == first["score"]
    assert forced.json()["score"] != first["score"]


def test_disqualifiers_are_visible_and_cap_prominence(app) -> None:
    _, _, body = _score(
        app,
        "ma-carol@example.com",
        required_skills="Rust",
        visa_sponsorship="required",
        stance=SponsorshipClass.EXPLICITLY_UNAVAILABLE,
    )

    codes = {item["code"] for item in body["disqualifiers"]}
    assert {"required_skill_missing", "sponsorship_unavailable"} <= codes
    assert body["has_disqualifier"] is True
    assert body["prominence_cap"] == 20
    assert body["display_score"] <= 20
    assert any(item["reason"] for item in body["disqualifiers"])


def test_unmet_mandatory_skill_is_disqualifier(app) -> None:
    _, _, body = _score(app, "ma-dave@example.com", mandatory=["Kubernetes"])

    assert any(item["code"] == "mandatory_skill_missing" for item in body["disqualifiers"])
    assert body["display_score"] <= 20


def test_unconfirmed_sponsorship_is_disqualifier(app) -> None:
    _, _, body = _score(
        app,
        "ma-eve@example.com",
        visa_sponsorship="required",
        stance=SponsorshipClass.NOT_MENTIONED,
    )

    assert any(item["code"] == "sponsorship_not_confirmed" for item in body["disqualifiers"])


def test_fuzzy_escalation_is_flagged_but_not_used(app) -> None:
    _, _, body = _score(
        app,
        "ma-frank@example.com",
        title="Marine Biologist",
        description="Field research on coral reefs in the Pacific.",
        mandatory=["Marine biology"],
        optional=["Diving"],
        job_titles="Marine Biologist",
    )

    assert body["ai_escalation_available"] is True
    assert body["ai_escalation_note"].startswith("Low lexical overlap")
    assert body["has_disqualifier"] is True


def test_match_requires_ownership(app) -> None:
    _, job_id = _seed("ma-grace@example.com")
    other_id, _ = _seed("ma-other@example.com")

    assert app.get(f"/jobs/{job_id}/match", headers=_headers(other_id)).status_code == 404
    assert app.post(f"/jobs/{job_id}/match", headers=_headers(other_id)).status_code == 404
    assert app.get(f"/jobs/{job_id}/match").status_code in {401, 403}
