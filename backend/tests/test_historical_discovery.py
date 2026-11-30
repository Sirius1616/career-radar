"""Historical discovery acceptance tests (issue #40)."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import session_scope
from app.main import create_app
from app.models.job import Job
from app.providers.jobs import FeedResponse, JobPosting
from app.services.discovery import LookbackWindow

PASSWORD = "correct-horse-battery"

AGES = [
    ("Fresh", 0.5),
    ("Recent", 2),
    ("TwentyDays", 20),
    ("Older31", 31),
    ("Ancient", 100),
    ("NoDate", None),
]


@pytest.fixture(scope="session")
def app(engine) -> Iterator[TestClient]:
    yield TestClient(create_app())


def _auth(client: TestClient, email: str) -> dict[str, str]:
    resp = client.post("/auth/register", json={"email": email, "password": PASSWORD})
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _register_employer(app: TestClient, headers: dict[str, str], email: str) -> None:
    from app.scraping import Page

    page = Page("u", "<html><title>E</title></html>", "E")
    with patch("app.api.employers.fetch_page", return_value=page):
        resp = app.post(
            "/employers",
            json={"career_url": f"https://jobs.lever.co/{email}", "name": "E"},
            headers=headers,
        )
    assert resp.status_code == 201, resp.text


def _feed(email: str) -> FeedResponse:
    postings = []
    for title, age in AGES:
        published_at = datetime.now(UTC) - timedelta(days=age) if age is not None else None
        postings.append(
            JobPosting(
                employer_name="E",
                title=title,
                source_url=f"https://jobs.lever.co/{email}/{title}",
                external_id=title,
                description="desc",
                description_format="text",
                fetched_at=datetime.now(UTC),
                published_at=published_at,
            )
        )
    return FeedResponse(
        postings=postings,
        fetched_at=datetime.now(UTC),
        feed_endpoint=f"https://jobs.lever.co/{email}",
    )


def _titles_for(email: str) -> set[str]:
    with session_scope() as session:
        user = session.scalar(select_user(email))
        assert user is not None
        return set(
            session.scalars(select(Job.title).where(Job.created_by == user.id)).all()
        )


def select_user(email: str):
    from app.models.user import User

    return select(User).where(User.email == email)


def _run(app: TestClient, headers: dict[str, str], body: dict | None = None) -> dict:
    kwargs = {"headers": headers}
    if body is not None:
        kwargs["json"] = body
    resp = app.post("/discovery/run", **kwargs)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_30_day_window_captures_in_range_and_ignores_older(app) -> None:
    email = "hist-alice@example.com"
    headers = _auth(app, email)
    _register_employer(app, headers, email)

    with patch.dict(
        "app.services.discovery.PROVIDER_FETCHERS", {"LEVER": lambda *_: _feed(email)}
    ):
        report = _run(app, headers, {"preset": "30d"})

    assert report["jobs_new"] == 4
    assert report["postings_seen"] == 4
    assert report["window_label"] == "30d"
    assert report["window_start"] and report["window_end"]
    assert _titles_for(email) == {"Fresh", "Recent", "TwentyDays", "NoDate"}


def test_preset_windows_24h_and_90d(app) -> None:
    short_email = "hist-bob@example.com"
    long_email = "hist-carol@example.com"
    short_headers = _auth(app, short_email)
    long_headers = _auth(app, long_email)
    _register_employer(app, short_headers, short_email)
    _register_employer(app, long_headers, long_email)

    with patch.dict(
        "app.services.discovery.PROVIDER_FETCHERS",
        {"LEVER": lambda endpoint, name: _feed(endpoint.rsplit("/", 1)[-1])},
    ):
        short = _run(app, short_headers, {"preset": "24h"})
        long = _run(app, long_headers, {"preset": "90d"})

    assert short["jobs_new"] == 2
    assert _titles_for(short_email) == {"Fresh", "NoDate"}
    assert long["jobs_new"] == 5
    assert _titles_for(long_email) == {"Fresh", "Recent", "TwentyDays", "Older31", "NoDate"}


def test_custom_range_filters_by_published_date(app) -> None:
    email = "hist-dave@example.com"
    headers = _auth(app, email)
    _register_employer(app, headers, email)
    now = datetime.now(UTC)
    start = (now - timedelta(days=21)).date().isoformat()
    end = (now - timedelta(days=19)).date().isoformat()

    with patch.dict(
        "app.services.discovery.PROVIDER_FETCHERS", {"LEVER": lambda *_: _feed(email)}
    ):
        report = _run(app, headers, {"start": start, "end": end})

    assert report["window_label"] == "custom"
    assert report["jobs_new"] == 2
    assert _titles_for(email) == {"TwentyDays", "NoDate"}


def test_invalid_window_requests_are_rejected(app) -> None:
    email = "hist-eve@example.com"
    headers = _auth(app, email)
    today = datetime.now(UTC).date().isoformat()

    assert app.post(
        "/discovery/run", headers=headers, json={"preset": "30d", "start": today}
    ).status_code == 422
    assert app.post("/discovery/run", headers=headers, json={"start": today}).status_code == 422
    assert app.post(
        "/discovery/run", headers=headers, json={"start": today, "end": "2020-01-01"}
    ).status_code == 422
    assert app.post("/discovery/run", headers=headers, json={"preset": "1y"}).status_code == 422
    assert app.post(
        "/discovery/run", headers=headers, json={"start": "yesterday", "end": today}
    ).status_code == 422
    assert app.post(
        "/discovery/run", headers=headers, json={"start": "2026-02-30", "end": today}
    ).status_code == 422


def test_saved_preferences_supply_default_window(app) -> None:
    email = "hist-frank@example.com"
    headers = _auth(app, email)
    _register_employer(app, headers, email)
    saved = app.put(
        "/preferences",
        headers=headers,
        json={"job_titles": [], "required_skills": [], "lookback_window": "24h"},
    )
    assert saved.status_code == 200, saved.text

    with patch.dict(
        "app.services.discovery.PROVIDER_FETCHERS", {"LEVER": lambda *_: _feed(email)}
    ):
        report = _run(app, headers)

    assert report["window_label"] == "24h"
    assert report["jobs_new"] == 2

    with patch.dict(
        "app.services.discovery.PROVIDER_FETCHERS", {"LEVER": lambda *_: _feed(email)}
    ):
        explicit_all = _run(app, headers, {"preset": None})

    assert explicit_all["window_label"] == "all"
    assert explicit_all["jobs_new"] == 4
    assert explicit_all["jobs_deduplicated"] == 2


def test_twenty_day_old_live_vacancy_is_available(app) -> None:
    email = "hist-grace@example.com"
    headers = _auth(app, email)
    _register_employer(app, headers, email)

    with patch.dict(
        "app.services.discovery.PROVIDER_FETCHERS", {"LEVER": lambda *_: _feed(email)}
    ):
        first = _run(app, headers, {"preset": "30d"})
        with session_scope() as session:
            user = session.scalar(select_user(email))
            job = session.scalar(
                select(Job).where(Job.title == "TwentyDays", Job.created_by == user.id)
            )
            stale = datetime.now(UTC) - timedelta(days=10)
            job.last_checked_at = stale
            job_id = job.id
        second = _run(app, headers, {"preset": "30d"})

    assert first["jobs_new"] == 4
    assert second["jobs_new"] == 0
    assert second["jobs_deduplicated"] == 4
    with session_scope() as session:
        job = session.get(Job, job_id)
        assert job.status not in {"closed", "unavailable"}
        assert job.last_checked_at > stale
        metadata = json.loads(job.feed_metadata)
        assert metadata["availability"] == {
            "status": "available",
            "checked_at": metadata["availability"]["checked_at"],
            "source": "feed_reread",
        }


def test_window_edges_and_missing_dates(app) -> None:
    now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    window = LookbackWindow.from_preset("30d", now=now)
    assert window.contains(None)
    assert window.contains(now - timedelta(days=29))
    assert not window.contains(now - timedelta(days=31))
    assert window.contains((now - timedelta(days=29)).replace(tzinfo=None))

    custom = LookbackWindow.from_dates("2026-11-01", "2026-11-30")
    assert custom.contains(datetime(2026, 11, 1, tzinfo=UTC))
    assert custom.contains(datetime(2026, 11, 30, 23, 59, tzinfo=UTC))
    assert not custom.contains(datetime(2026, 10, 31, 23, 59, tzinfo=UTC))
