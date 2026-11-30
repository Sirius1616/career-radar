"""Saved-job workflow, detail and comparison tests (issue #49)."""

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db import session_scope
from app.main import create_app
from app.models.employer import Employer
from app.models.job import Job
from app.models.saved_job import SavedJob
from app.models.sponsorship import SponsorshipClass, SponsorshipClassification
from app.models.user import User
from app.security import create_access_token, hash_password

PASSWORD = "correct-horse-battery"


@pytest.fixture(scope="session")
def app(engine) -> Iterator[TestClient]:
    yield TestClient(create_app())


def _headers(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(uuid.UUID(user_id))}"}


def _seed(email: str, job_count: int = 1) -> tuple[str, list[str]]:
    with session_scope() as session:
        user = User(email=email, password_hash=hash_password(PASSWORD))
        session.add(user)
        session.flush()
        employer = Employer(
            created_by=user.id,
            name="Example",
            career_url=f"https://example.com/{email}",
            normalized_url=f"https://example.com/{email}",
            ats_provider=None,
        )
        session.add(employer)
        session.flush()
        job_ids: list[str] = []
        for index in range(job_count):
            job = Job(
                employer_id=employer.id,
                created_by=user.id,
                title=f"Backend Engineer {index + 1}",
                source_url=f"https://example.com/{email}/jobs/{index + 1}",
                dedupe_key=f"saved-{email}-{index + 1}",
                published_at=datetime.now(UTC) - timedelta(days=index + 1),
                first_seen_at=datetime.now(UTC),
                last_seen_at=datetime.now(UTC),
                last_checked_at=datetime.now(UTC),
                status="analysed",
                location="London, UK",
                description="Full-time role. Salary £70,000 per year. Python and FastAPI.",
                description_format="text",
                feed_metadata=json.dumps(
                    {"source": "manual-test", "feed_url": "https://example.com/feed.xml"}
                ),
            )
            session.add(job)
            session.flush()
            job_ids.append(str(job.id))
            if index == 0:
                session.add(
                    SponsorshipClassification(
                        job_id=job.id,
                        created_by=user.id,
                        content_hash="sponsor",
                        classification=SponsorshipClass.EXPLICITLY_AVAILABLE.value,
                        confidence=0.95,
                        evidence=json.dumps([{"quote": "Visa sponsorship available"}]),
                        source_urls=json.dumps([job.source_url]),
                        verified_at=datetime.now(UTC),
                        classification_failed=False,
                    )
                )
        session.flush()
        return str(user.id), job_ids


def _saved_count(user_id: str, job_id: str) -> int:
    with session_scope() as session:
        return int(
            session.scalar(
                select(func.count())
                .select_from(SavedJob)
                .where(SavedJob.user_id == uuid.UUID(user_id), SavedJob.job_id == uuid.UUID(job_id))
            )
            or 0
        )


def test_save_twice_is_noop_with_no_duplicate_rows(app) -> None:
    user_id, ids = _seed("save-twice@example.com", 1)
    job_id = ids[0]

    first = app.post(f"/jobs/{job_id}/save", headers=_headers(user_id))
    second = app.post(f"/jobs/{job_id}/save", headers=_headers(user_id))

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["id"] == second.json()["id"]
    assert _saved_count(user_id, job_id) == 1


def test_status_and_application_progress_persist_in_detail(app) -> None:
    user_id, ids = _seed("status@example.com", 1)
    job_id = ids[0]
    app.post(f"/jobs/{job_id}/save", headers=_headers(user_id))

    interesting = app.patch(
        f"/jobs/{job_id}/status",
        headers=_headers(user_id),
        json={"status": "interesting"},
    )
    assert interesting.json()["status"] == "interesting"

    applied = app.patch(
        f"/jobs/{job_id}/status",
        headers=_headers(user_id),
        json={"status": "applied", "application_status": "interviewing"},
    )
    assert applied.json()["status"] == "applied"
    assert applied.json()["application_status"] == "interviewing"

    detail = app.get(f"/jobs/{job_id}/detail", headers=_headers(user_id)).json()
    assert detail["saved"]["status"] == "applied"
    assert detail["saved"]["application_status"] == "interviewing"

    rejected = app.patch(
        f"/jobs/{job_id}/status",
        headers=_headers(user_id),
        json={"status": "rejected"},
    )
    assert rejected.json()["status"] == "rejected"
    after = app.get(f"/jobs/{job_id}/detail", headers=_headers(user_id)).json()
    assert after["saved"]["status"] == "rejected"
    assert after["saved"]["application_status"] == "interviewing"


def test_detail_includes_original_description_provenance_sponsorship_and_match(app) -> None:
    user_id, ids = _seed("detail@example.com", 1)
    job_id = ids[0]
    scored = app.post(f"/jobs/{job_id}/match", headers=_headers(user_id)).json()

    detail = app.get(f"/jobs/{job_id}/detail", headers=_headers(user_id)).json()

    assert detail["description"] == "Full-time role. Salary £70,000 per year. Python and FastAPI."
    assert detail["provenance"]["feed_metadata"]["source"] == "manual-test"
    assert detail["sponsorship"]["classification"] == "explicitly_available"
    assert detail["match"]["score"] == scored["score"]
    assert detail["match"]["breakdown"] == scored["breakdown"]
    assert detail["saved"] is None


def test_compare_returns_requested_jobs_and_rejects_invalid_input(app) -> None:
    user_id, job_ids = _seed("compare@example.com", 6)

    response = app.post(
        "/jobs/compare", headers=_headers(user_id), json={"job_ids": job_ids[:3]}
    )
    assert response.status_code == 200, response.text
    assert [item["job_id"] for item in response.json()["jobs"]] == job_ids[:3]

    too_many = app.post(
        "/jobs/compare", headers=_headers(user_id), json={"job_ids": job_ids}
    )
    assert too_many.status_code == 422

    duplicates = app.post(
        "/jobs/compare",
        headers=_headers(user_id),
        json={"job_ids": [job_ids[0], job_ids[0]]},
    )
    assert duplicates.status_code == 422


def test_job_list_filters_status_score_and_sponsorship(app) -> None:
    user_id, job_ids = _seed("filters@example.com", 2)
    first, second = job_ids
    app.post(f"/jobs/{first}/save", headers=_headers(user_id))
    app.patch(
        f"/jobs/{first}/status",
        headers=_headers(user_id),
        json={"status": "interesting"},
    )
    app.post(f"/jobs/{first}/match", headers=_headers(user_id))
    app.post(f"/jobs/{second}/match", headers=_headers(user_id))

    all_jobs = app.get("/jobs", headers=_headers(user_id)).json()
    assert len(all_jobs) == 2

    interesting = app.get(
        "/jobs", headers=_headers(user_id), params={"status": "interesting"}
    ).json()
    assert [item["job_id"] for item in interesting] == [first]

    sponsored = app.get(
        "/jobs",
        headers=_headers(user_id),
        params={"sponsorship_class": "explicitly_available"},
    ).json()
    assert [item["job_id"] for item in sponsored] == [first]

    too_high = app.get(
        "/jobs", headers=_headers(user_id), params={"min_match_score": 101}
    )
    assert too_high.status_code == 422

    high_score = app.get(
        "/jobs", headers=_headers(user_id), params={"min_match_score": 1}
    ).json()
    assert len(high_score) == 2


def test_saved_job_routes_require_ownership(app) -> None:
    _, ids = _seed("owner@example.com", 1)
    job_id = ids[0]
    other_id, _ = _seed("other@example.com", 1)

    assert app.post(f"/jobs/{job_id}/save", headers=_headers(other_id)).status_code == 404
    assert app.get(f"/jobs/{job_id}/detail", headers=_headers(other_id)).status_code == 404
