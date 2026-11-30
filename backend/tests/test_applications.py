"""Application state machine and audit-log tests (issue #53)."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import session_scope
from app.main import create_app
from app.models.application import Application, ApplicationEvent
from app.models.cv_document import CvDocument
from app.models.employer import Employer
from app.models.job import Job
from app.models.user import User
from app.security import create_access_token, hash_password
from app.services.applications import ALLOWED_TRANSITIONS, create_application, transition

PASSWORD = "correct-horse-battery"


@pytest.fixture(scope="session")
def app(engine) -> Iterator[TestClient]:
    yield TestClient(create_app())


def _headers(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(uuid.UUID(user_id))}"}


def _seed(email: str) -> tuple[str, str]:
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
        job = Job(
            employer_id=employer.id,
            created_by=user.id,
            title="Backend Engineer",
            source_url=f"https://example.com/{email}/job",
            dedupe_key=f"application-{email}",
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
        return str(user.id), str(job.id)


VALID = [
    (from_state, to_state)
    for from_state, targets in ALLOWED_TRANSITIONS.items()
    for to_state in sorted(targets)
]
INVALID = [
    ("draft", "interview"),
    ("draft", "offer"),
    ("ready", "submitted"),
    ("submitted", "offer"),
    ("interview", "draft"),
    ("offer", "submitted"),
    ("rejected", "ready"),
    ("withdrawn", "draft"),
]
INVALID = [
    (source, target)
    for source, target in INVALID
    if target not in ALLOWED_TRANSITIONS[source]
]


@pytest.mark.parametrize(("from_state", "to_state"), VALID)
def test_valid_transitions_are_logged(
    db_session: Session, from_state: str, to_state: str
) -> None:
    user_id, job_id = _seed(f"valid-{from_state}-{to_state}@example.com")
    job = db_session.get(Job, uuid.UUID(job_id))
    assert job is not None
    application = create_application(db_session, job)
    application.state = from_state
    db_session.flush()

    transition(
        db_session,
        application,
        to_state=to_state,
        actor_id=uuid.UUID(user_id),
        reason="acceptance-test",
        submission_confirmation=(
            {"reference": "REF-1"} if to_state == "submitted" else None
        ),
    )

    assert application.state == to_state
    events = db_session.scalars(
        select(ApplicationEvent)
        .where(ApplicationEvent.application_id == application.id)
        .order_by(ApplicationEvent.created_at.asc())
    ).all()
    assert [(event.from_state, event.to_state) for event in events][-1] == (
        from_state,
        to_state,
    )
    assert events[-1].actor_id == uuid.UUID(user_id)
    assert events[-1].reason == "acceptance-test"


@pytest.mark.parametrize(("from_state", "to_state"), INVALID)
def test_invalid_transitions_are_rejected(
    db_session: Session, from_state: str, to_state: str
) -> None:
    user_id, job_id = _seed(f"invalid-{from_state}-{to_state}@example.com")
    job = db_session.get(Job, uuid.UUID(job_id))
    assert job is not None
    application = create_application(db_session, job)
    application.state = from_state

    with pytest.raises(ValueError, match="Invalid transition"):
        transition(
            db_session,
            application,
            to_state=to_state,
            actor_id=uuid.UUID(user_id),
            submission_confirmation={"reference": "REF-1"},
        )


def test_duplicate_application_is_blocked(app) -> None:
    user_id, job_id = _seed("duplicate@example.com")
    payload = {"job_id": job_id}
    assert app.post("/applications", headers=_headers(user_id), json=payload).status_code == 200
    duplicate = app.post("/applications", headers=_headers(user_id), json=payload)
    assert duplicate.status_code == 409

    with session_scope() as session:
        count = session.scalar(
            select(func.count())
            .select_from(Application)
            .where(Application.user_id == uuid.UUID(user_id))
        )
    assert int(count or 0) == 1


def test_unapproved_documents_cannot_be_attached(app) -> None:
    user_id, job_id = _seed("unapproved@example.com")
    with session_scope() as session:
        document = CvDocument(
            user_id=uuid.UUID(user_id),
            job_id=uuid.UUID(job_id),
            version=1,
            content_hash="x" * 64,
            content="{}",
            approved=False,
        )
        session.add(document)
        session.flush()
        document_id = str(document.id)

    response = app.post(
        "/applications",
        headers=_headers(user_id),
        json={"job_id": job_id, "cv_document_id": document_id},
    )
    assert response.status_code == 400
    assert "approved CV" in response.json()["detail"]


def test_submission_requires_confirmation_and_keeps_audit_trail(app) -> None:
    user_id, job_id = _seed("confirmation@example.com")
    created = app.post(
        "/applications", headers=_headers(user_id), json={"job_id": job_id}
    ).json()
    application_id = created["id"]

    ready = app.post(
        f"/applications/{application_id}/transition",
        headers=_headers(user_id),
        json={"to_state": "ready", "reason": "documents reviewed"},
    )
    assert ready.json()["state"] == "ready"

    missing = app.post(
        f"/applications/{application_id}/transition",
        headers=_headers(user_id),
        json={"to_state": "submitted"},
    )
    assert missing.status_code == 400

    submitted = app.post(
        f"/applications/{application_id}/transition",
        headers=_headers(user_id),
        json={
            "to_state": "submitted",
            "submission_confirmation": {"reference": "APP-123"},
            "follow_up_at": "2026-12-10T00:00:00Z",
        },
    ).json()
    assert submitted["state"] == "submitted"
    assert submitted["submission_confirmation"] == {"reference": "APP-123"}
    assert [event["to_state"] for event in submitted["events"]] == [
        "draft",
        "ready",
        "submitted",
    ]


def test_application_routes_require_ownership(app) -> None:
    owner_id, job_id = _seed("app-owner@example.com")
    other_id, _ = _seed("app-other@example.com")
    created = app.post(
        "/applications", headers=_headers(owner_id), json={"job_id": job_id}
    ).json()

    assert (
        app.get(f"/applications/{created['id']}", headers=_headers(other_id)).status_code == 404
    )
