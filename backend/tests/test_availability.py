"""Availability re-check acceptance tests (issue #41) — no live network calls."""

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.db import session_scope
from app.main import create_app
from app.models.employer import Employer
from app.models.job import Job
from app.models.user import User
from app.providers.jobs import FeedError, FeedResponse, JobPosting
from app.security import create_access_token, hash_password
from app.services import availability
from app.services.availability import _fingerprint, available_jobs

PASSWORD = "correct-horse-battery"
TITLE = "Backend Engineer"
DESCRIPTION = "Build APIs with Python"
PUBLISHED = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)


@pytest.fixture(scope="session")
def app(engine) -> Iterator[TestClient]:
    yield TestClient(create_app())


def _headers(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(uuid.UUID(user_id))}"}


def _seed(
    email: str,
    *,
    status: str = "analysed",
    feed_endpoint: str | None = "https://feeds.example/jobs",
    checked_at: datetime | None = None,
    fingerprint: str | None = "stale",
    user_id: uuid.UUID | None = None,
) -> tuple[str, str, str]:
    with session_scope() as session:
        if user_id is None:
            user = User(email=email, password_hash=hash_password(PASSWORD))
            session.add(user)
            session.flush()
        else:
            user = session.get(User, user_id)
        employer = Employer(
            created_by=user.id,
            name="E",
            career_url=f"https://example.com/{email}",
            normalized_url=f"https://example.com/{email}",
            ats_provider="LEVER" if feed_endpoint else None,
            feed_endpoint=feed_endpoint,
        )
        session.add(employer)
        session.flush()
        metadata = {"provider": "LEVER" if feed_endpoint else "DIRECT"}
        if fingerprint is not None:
            metadata["availability"] = {"status": "open", "fingerprint": fingerprint}
        job = Job(
            employer_id=employer.id,
            created_by=user.id,
            title=TITLE,
            source_url=f"https://example.com/jobs/{email}",
            dedupe_key=f"avail-{email}",
            published_at=PUBLISHED,
            first_seen_at=datetime.now(UTC),
            last_seen_at=datetime.now(UTC),
            last_checked_at=checked_at,
            status=status,
            description=DESCRIPTION,
            description_format="text",
            feed_metadata=json.dumps(metadata),
        )
        session.add(job)
        session.flush()
        return str(user.id), str(job.id), job.source_url


def _posting(url: str, **overrides) -> JobPosting:
    values = {
        "employer_name": "E",
        "title": TITLE,
        "source_url": url,
        "external_id": "1",
        "description": DESCRIPTION,
        "description_format": "text",
        "fetched_at": datetime.now(UTC),
        "published_at": PUBLISHED,
    }
    values.update(overrides)
    return JobPosting(**values)


def _feed(*postings: JobPosting) -> FeedResponse:
    return FeedResponse(
        postings=list(postings),
        fetched_at=datetime.now(UTC),
        feed_endpoint="https://feeds.example/jobs",
    )


def _job(user_id: str, job_id: str) -> Job:
    with session_scope() as session:
        return session.get(Job, uuid.UUID(job_id))


def test_missing_feed_entry_closes_job_and_excludes_from_recommendations(app) -> None:
    user_id, job_id, _ = _seed(
        "av-alice@example.com", checked_at=datetime.now(UTC) - timedelta(days=1)
    )
    with patch.dict(availability.PROVIDER_FETCHERS, {"LEVER": lambda *_: _feed()}):
        response = app.post(f"/jobs/{job_id}/recheck", headers=_headers(user_id))

    assert response.status_code == 200, response.text
    assert response.json()["current"] == "closed"
    job = _job(user_id, job_id)
    assert job.status == "closed"
    assert json.loads(job.feed_metadata)["availability"]["status"] == "closed"
    with session_scope() as session:
        ids = [row.id for row in available_jobs(session, uuid.UUID(user_id))]
        assert uuid.UUID(job_id) not in ids


def test_unchanged_live_job_skips_full_fetch_and_ai(app) -> None:
    fingerprint = _fingerprint(TITLE, PUBLISHED, DESCRIPTION)
    user_id, job_id, source_url = _seed(
        "av-bob@example.com", fingerprint=fingerprint, checked_at=None
    )
    with (
        patch.dict(
            availability.PROVIDER_FETCHERS,
            {"LEVER": lambda *_: _feed(_posting(source_url))},
        ),
        patch.object(availability, "fetch_job_content") as full_fetch,
        patch("app.ai.gateway.get_caller") as get_caller,
    ):
        response = app.post(f"/jobs/{job_id}/recheck", headers=_headers(user_id))

    assert response.json()["current"] == "open"
    assert response.json()["needs_reanalysis"] is False
    assert _job(user_id, job_id).status == "analysed"
    full_fetch.assert_not_called()
    get_caller.assert_not_called()


def test_changed_feed_entry_triggers_one_full_fetch(app) -> None:
    user_id, job_id, source_url = _seed("av-carol@example.com")
    with (
        patch.dict(
            availability.PROVIDER_FETCHERS,
            {
                "LEVER": lambda *_: _feed(
                    _posting(source_url, description="Updated responsibilities")
                )
            },
        ),
        patch.object(availability, "fetch_job_content") as full_fetch,
    ):
        response = app.post(f"/jobs/{job_id}/recheck", headers=_headers(user_id))

    assert response.json()["needs_reanalysis"] is True
    full_fetch.assert_called_once_with(source_url)
    assert _job(user_id, job_id).status == "analysed"


def test_failed_full_fetch_keeps_feed_liveness_without_reanalysis(app) -> None:
    user_id, job_id, source_url = _seed("av-fetch-fail@example.com")
    with (
        patch.dict(
            availability.PROVIDER_FETCHERS,
            {"LEVER": lambda *_: _feed(_posting(source_url, title="Renamed"))},
        ),
        patch.object(
            availability,
            "fetch_job_content",
            side_effect=availability.FetchError("page unreachable"),
        ) as full_fetch,
        patch("app.ai.gateway.get_caller") as get_caller,
    ):
        response = app.post(f"/jobs/{job_id}/recheck", headers=_headers(user_id))

    assert response.json()["current"] == "open"
    assert response.json()["source"] == "feed_full_fetch_failed"
    assert response.json()["needs_reanalysis"] is False
    assert _job(user_id, job_id).status == "analysed"
    full_fetch.assert_called_once_with(source_url)
    get_caller.assert_not_called()


@pytest.mark.parametrize(
    "code,expected", [(200, "open"), (404, "closed"), (410, "closed"), (503, "unknown")]
)
def test_head_fallback_maps_status_codes(app, code: int, expected: str) -> None:
    user_id, job_id, source_url = _seed(
        f"av-head-{code}@example.com", feed_endpoint=None, fingerprint=None
    )
    with (
        patch.object(availability, "validate_public_url", return_value=source_url),
        patch.object(httpx, "head", return_value=httpx.Response(code)),
    ):
        response = app.post(f"/jobs/{job_id}/recheck", headers=_headers(user_id))

    assert response.json()["current"] == expected
    assert response.json()["source"] == "head"
    if expected == "closed":
        assert _job(user_id, job_id).status == "closed"


def test_unreachable_or_private_sources_are_unknown(app) -> None:
    user_id, job_id, source_url = _seed(
        "av-dave@example.com", feed_endpoint=None, fingerprint=None
    )
    with (
        patch.object(availability, "validate_public_url", return_value=source_url),
        patch.object(httpx, "head", side_effect=httpx.ConnectError("offline")),
    ):
        response = app.post(f"/jobs/{job_id}/recheck", headers=_headers(user_id))
    assert response.json()["current"] == "unknown"

    private_user_id, private_id, _ = _seed(
        "av-private@example.com", feed_endpoint=None, fingerprint=None
    )
    with (
        patch.object(
            availability,
            "validate_public_url",
            side_effect=availability.FetchError("private address"),
        ),
        patch.object(httpx, "head") as head,
    ):
        private = app.post(f"/jobs/{private_id}/recheck", headers=_headers(private_user_id))
    assert private.json()["current"] == "unknown"
    head.assert_not_called()


def test_reappearing_feed_entry_reopens_job(app) -> None:
    user_id, job_id, source_url = _seed(
        "av-eve@example.com",
        status="closed",
        fingerprint=_fingerprint(TITLE, PUBLISHED, DESCRIPTION),
    )
    with patch.dict(
        availability.PROVIDER_FETCHERS, {"LEVER": lambda *_: _feed(_posting(source_url))}
    ):
        response = app.post(f"/jobs/{job_id}/recheck", headers=_headers(user_id))

    assert response.json()["previous"] == "closed"
    assert response.json()["current"] == "open"
    assert _job(user_id, job_id).status == "new"


def test_bulk_recheck_isolates_feed_errors_and_reopens_closed_jobs(app) -> None:
    user_id, job_id, source_url = _seed("av-frank@example.com", fingerprint=None)
    _, closed_id, _ = _seed(
        "av-closed@example.com",
        status="closed",
        fingerprint=None,
        user_id=uuid.UUID(user_id),
    )
    with (
        patch.dict(
            availability.PROVIDER_FETCHERS,
            {"LEVER": lambda *_: (_ for _ in ()).throw(FeedError("feed down"))},
        ),
        patch.object(availability, "validate_public_url", return_value=source_url),
        patch.object(httpx, "head", return_value=httpx.Response(200)),
    ):
        response = app.post("/availability/recheck", headers=_headers(user_id))

    body = response.json()
    assert body["jobs_checked"] == 2
    assert body["jobs_open"] == 2
    assert {item["job_id"] for item in body["results"]} == {job_id, closed_id}
    assert _job(user_id, closed_id).status == "new"


def test_recheck_requires_ownership(app) -> None:
    _, job_id, _ = _seed("av-grace@example.com", fingerprint=None)
    other_id, _, _ = _seed("av-other@example.com", fingerprint=None)

    assert (
        app.post(f"/jobs/{job_id}/recheck", headers=_headers(other_id)).status_code == 404
    )
    assert app.post(f"/jobs/{job_id}/recheck").status_code in {401, 403}


def test_availability_predicate_and_selector(app) -> None:
    from app.services.availability import availability_of

    user_id, job_id, _ = _seed(
        "av-henry@example.com", status="new", checked_at=None, fingerprint=None
    )
    with session_scope() as session:
        job = session.get(Job, uuid.UUID(job_id))
        assert availability_of(job) == availability.Availability.UNKNOWN
        job.last_checked_at = datetime.now(UTC)
        assert availability_of(job) == availability.Availability.OPEN
        job.status = "closed"
        assert availability_of(job) == availability.Availability.CLOSED
        assert uuid.UUID(job_id) not in [
            row.id for row in available_jobs(session, uuid.UUID(user_id))
        ]
