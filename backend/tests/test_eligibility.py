"""Eligibility acceptance tests (issue #46): one fixture per outlook, no AI calls."""

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import session_scope
from app.main import create_app
from app.models.analysis import JobAnalysis
from app.models.eligibility import EligibilityRoute
from app.models.employer import Employer
from app.models.job import Job
from app.models.sponsorship import SponsorshipClass, SponsorshipClassification
from app.models.user import User
from app.security import create_access_token, hash_password
from app.services.eligibility import VERIFICATION_INTERVAL

PASSWORD = "correct-horse-battery"


@pytest.fixture(scope="session")
def app(engine) -> Iterator[TestClient]:
    yield TestClient(create_app())


def _headers(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(uuid.UUID(user_id))}"}


def _seed(
    email: str,
    *,
    title: str = "Senior Software Engineer",
    location: str = "London, UK",
    salary: str | None = "£55,000 per year",
    stance: SponsorshipClass = SponsorshipClass.EXPLICITLY_AVAILABLE,
    with_analysis: bool = True,
) -> tuple[str, str, uuid.UUID]:
    description = f"{title} in {location}. Salary {salary or 'not disclosed'}."
    with session_scope() as session:
        user = User(email=email, password_hash=hash_password(PASSWORD))
        session.add(user)
        session.flush()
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
            dedupe_key=f"elig-{email}",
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
        verified = {"salary_text": {"value": salary, "source": "pattern"}} if salary else {}
        if with_analysis:
            session.add(
                JobAnalysis(
                    job_id=job.id,
                    created_by=user.id,
                    content_hash="analysis-hash",
                    verified_fields=json.dumps(verified),
                    structured_analysis=json.dumps({"ai_derived": True, "analysis": {}}),
                    analysed_at=datetime.now(UTC),
                    analysis_failed=False,
                )
            )
        session.add(
            SponsorshipClassification(
                job_id=job.id,
                created_by=user.id,
                content_hash="sponsorship-hash",
                classification=stance.value,
                confidence=0.9,
                evidence="[]",
                source_urls=json.dumps([job.source_url]),
                verified_at=datetime.now(UTC),
                classification_failed=False,
            )
        )
        session.flush()
        return str(user.id), str(job.id), job.id


def _assess(app, email: str, **kwargs) -> tuple[str, str, dict]:
    user_id, job_id, _ = _seed(email, **kwargs)
    response = app.post(f"/jobs/{job_id}/eligibility", headers=_headers(user_id))
    assert response.status_code == 200, response.text
    return user_id, job_id, response.json()


def test_likely_when_explicit_sponsorship_and_route_requirements_met(app) -> None:
    _, _, body = _assess(app, "el-alice@example.com")

    assert body["outlook"] == "likely"
    assert body["route_slug"] == "uk-skilled-worker"
    assert body["details"]["cited_requirements"]
    assert body["details"]["missing_evidence"] == []
    assert body["details"]["uncertainty"]["caveat"].startswith("Informational only")
    assert body["details"]["sponsorship"]["classification"] == "explicitly_available"


def test_possible_when_sponsorship_is_case_by_case(app) -> None:
    _, _, body = _assess(
        app, "el-bob@example.com", stance=SponsorshipClass.POTENTIALLY_AVAILABLE
    )

    assert body["outlook"] == "possible"
    assert any("case-by-case" in item for item in body["details"]["missing_evidence"])


def test_unlikely_when_salary_below_route_threshold(app) -> None:
    _, _, body = _assess(app, "el-carol@example.com", salary="£30,000 per year")

    assert body["outlook"] == "unlikely"
    assert any("below the route threshold" in item for item in body["details"]["reasons"])


def test_unlikely_when_occupation_not_on_route_list(app) -> None:
    _, _, body = _assess(app, "el-dave@example.com", title="Accountant")

    assert body["outlook"] == "unlikely"
    assert any("occupation keywords" in item for item in body["details"]["reasons"])


def test_unlikely_when_employer_refuses_sponsorship(app) -> None:
    _, _, body = _assess(
        app, "el-eve@example.com", stance=SponsorshipClass.EXPLICITLY_UNAVAILABLE
    )

    assert body["outlook"] == "unlikely"
    assert any("explicitly states" in item for item in body["details"]["reasons"])


def test_uncertain_without_explicit_sponsorship_evidence(app) -> None:
    _, _, body = _assess(app, "el-frank@example.com", stance=SponsorshipClass.NOT_MENTIONED)

    assert body["outlook"] == "uncertain"
    assert any("sponsorship statement" in item for item in body["details"]["missing_evidence"])


def test_uncertain_without_matching_route_or_salary(app) -> None:
    _, _, no_route = _assess(app, "el-grace@example.com", location="Unknown")

    assert no_route["outlook"] == "uncertain"
    assert any("visa route" in item for item in no_route["details"]["missing_evidence"])

    _, _, no_salary = _assess(app, "el-heidi@example.com", salary=None)
    assert no_salary["outlook"] == "uncertain"
    assert any("annual salary" in item for item in no_salary["details"]["missing_evidence"])


def test_currency_mismatch_is_uncertain(app) -> None:
    _, _, body = _assess(app, "el-ivan@example.com", salary="$100,000 per year")

    assert body["outlook"] == "uncertain"
    assert any("GBP" in item for item in body["details"]["missing_evidence"])


def test_weekly_verification_hook_and_force_refresh(app) -> None:
    user_id, job_id, first = _assess(app, "el-judy@example.com")
    assert (
        datetime.fromisoformat(first["details"]["next_verification"])
        - datetime.fromisoformat(first["assessed_at"])
        == VERIFICATION_INTERVAL
    )

    cached = app.post(
        f"/jobs/{job_id}/eligibility", headers=_headers(user_id), params={"force": "false"}
    )
    assert cached.json()["assessed_at"] == first["assessed_at"]

    try:
        with session_scope() as session:
            route = session.scalar(
                select(EligibilityRoute).where(EligibilityRoute.slug == "uk-skilled-worker")
            )
            route.salary_threshold_annual = 90000
            session.add(route)

        refreshed = app.post(
            f"/jobs/{job_id}/eligibility",
            headers=_headers(user_id),
            params={"force": "true"},
        )
        assert refreshed.json()["outlook"] == "unlikely"
        assert refreshed.json()["assessed_at"] != first["assessed_at"]
    finally:
        with session_scope() as session:
            route = session.scalar(
                select(EligibilityRoute).where(EligibilityRoute.slug == "uk-skilled-worker")
            )
            route.salary_threshold_annual = 38000
            session.add(route)


def test_routes_come_from_editable_table(app) -> None:
    user_id, _, _ = _seed("el-ken@example.com")
    response = app.get("/eligibility/routes", headers=_headers(user_id))

    assert response.status_code == 200
    slugs = {route["slug"] for route in response.json()}
    assert {"uk-skilled-worker", "eu-blue-card", "us-h1b"} <= slugs
    uk = next(route for route in response.json() if route["slug"] == "uk-skilled-worker")
    assert uk["currency"] == "GBP"


def test_eligibility_requires_ownership(app) -> None:
    _, job_id, _ = _seed("el-leo@example.com")
    other_id, _, _ = _seed("el-mia@example.com")

    assert (
        app.get(f"/jobs/{job_id}/eligibility", headers=_headers(other_id)).status_code == 404
    )
    assert (
        app.post(f"/jobs/{job_id}/eligibility", headers=_headers(other_id)).status_code == 404
    )
    assert app.get(f"/jobs/{job_id}/eligibility").status_code in {401, 403}
