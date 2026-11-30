"""Authorised submission execution and status tracking tests (issue #55)."""

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.api.submissions import get_submission_transport
from app.db import session_scope
from app.main import create_app
from app.models.application import Application, Submission, SubmissionAuthorization
from app.models.employer import Employer
from app.models.job import Job
from app.models.user import User
from app.security import create_access_token, hash_password
from app.services.applications import events_for, transition
from app.services.submissions import (
    StatusUpdate,
    SubmissionReceipt,
    authorize_submission,
    check_due_submissions,
    check_submission_status,
    execute_submission,
)

PASSWORD = "correct-horse-battery"


@pytest.fixture(scope="session")
def client(engine) -> Iterator[TestClient]:
    yield TestClient(create_app())


class FakeTransport:
    def __init__(self, updates: list[StatusUpdate] | None = None) -> None:
        self.name = "fake-ats"
        self.submitted: list[dict] = []
        self.updates = updates or []

    def submit(self, payload: dict) -> SubmissionReceipt:
        self.submitted.append(payload)
        return SubmissionReceipt(
            reference="REF-123",
            confirmation={"provider": "greenhouse", "accepted": True},
        )

    def check_status(self, reference: str) -> StatusUpdate:
        assert reference == "REF-123"
        return self.updates.pop(0)


def _headers(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(uuid.UUID(user_id))}"}


def _seed(email: str) -> tuple[str, str, str]:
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
            dedupe_key=f"submission-{email}",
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
        application = Application(
            user_id=user.id,
            job_id=job.id,
            state="draft",
            answers=json.dumps({}),
        )
        session.add(application)
        session.flush()
        transition(session, application, to_state="ready", actor_id=user.id)
        return str(user.id), str(job.id), str(application.id)


def _payload(suffix: str = "v1") -> dict:
    return {
        "form_draft": {"can_submit": True, "submission_blocked": False},
        "values": {"why": "Verified Python experience"},
        "suffix": suffix,
    }


def _authorize(user_id: str, application_id: str, payload: dict) -> str:
    with session_scope() as session:
        application = session.get(Application, uuid.UUID(application_id))
        assert application is not None
        authorization = authorize_submission(
            session, application, payload=payload, user_id=uuid.UUID(user_id)
        )
        return str(authorization.id)


def _execute(
    user_id: str, application_id: str, payload: dict, transport: FakeTransport
) -> Submission:
    with session_scope() as session:
        application = session.get(Application, uuid.UUID(application_id))
        assert application is not None
        return execute_submission(
            session,
            application,
            payload=payload,
            transport=transport,
            user_id=uuid.UUID(user_id),
        )


def test_approved_submission_stores_receipt_and_moves_to_submitted() -> None:
    user_id, _, application_id = _seed("submit-approved@example.com")
    payload = _payload()
    authorization_id = _authorize(user_id, application_id, payload)
    transport = FakeTransport()

    submission = _execute(user_id, application_id, payload, transport)

    with session_scope() as session:
        application = session.get(Application, uuid.UUID(application_id))
        assert application is not None
        assert application.state == "submitted"
        assert json.loads(application.submission_confirmation or "{}")["reference"] == "REF-123"
        assert application.follow_up_at is not None
        assert application.follow_up_at > datetime.now(UTC)
        authorization = session.get(
            SubmissionAuthorization, uuid.UUID(authorization_id)
        )
        assert authorization is not None
        assert authorization.used_at is not None
        assert submission.reference == "REF-123"
        assert submission.transport == "fake-ats"
        assert json.loads(submission.payload) == payload
        assert json.loads(submission.confirmation)["accepted"] is True
        assert transport.submitted == [payload]


def test_execution_without_approval_is_impossible() -> None:
    user_id, _, application_id = _seed("submit-no-approval@example.com")
    transport = FakeTransport()

    with pytest.raises(PermissionError, match="authorisation"):
        _execute(user_id, application_id, _payload(), transport)

    assert transport.submitted == []


def test_approval_for_different_payload_cannot_be_reused() -> None:
    user_id, _, application_id = _seed("submit-payload-mismatch@example.com")
    _authorize(user_id, application_id, _payload("approved"))
    transport = FakeTransport()

    with pytest.raises(PermissionError, match="authorisation"):
        _execute(user_id, application_id, _payload("different"), transport)

    assert transport.submitted == []


def test_execution_rejects_a_different_user() -> None:
    user_id, _, application_id = _seed("submit-owner@example.com")
    other_user_id, _, _ = _seed("submit-other@example.com")
    _authorize(user_id, application_id, _payload())
    with session_scope() as session:
        application = session.get(Application, uuid.UUID(application_id))
        assert application is not None
        with pytest.raises(PermissionError, match="does not belong"):
            execute_submission(
                session,
                application,
                payload=_payload(),
                transport=FakeTransport(),
                user_id=uuid.UUID(other_user_id),
            )


def test_status_check_updates_state_and_audit_log() -> None:
    user_id, _, application_id = _seed("submit-status@example.com")
    payload = _payload()
    _authorize(user_id, application_id, payload)
    submission = _execute(user_id, application_id, payload, FakeTransport())
    transport = FakeTransport([StatusUpdate("interview", {"source": "ATS webhook"})])

    with session_scope() as session:
        stored = session.get(Submission, submission.id)
        assert stored is not None
        check_submission_status(session, stored, transport=transport)
        application = session.get(Application, uuid.UUID(application_id))
        assert application is not None
        assert application.state == "interview"
        assert stored.status == "interview"
        assert stored.last_checked_at is not None
        events = events_for(session, application.id)
        assert events[-1].reason == "status_check"
        assert events[-1].to_state == "interview"


def test_daily_status_hook_checks_only_due_submissions() -> None:
    user_id, _, application_id = _seed("submit-due@example.com")
    payload = _payload()
    _authorize(user_id, application_id, payload)
    submission = _execute(user_id, application_id, payload, FakeTransport())
    with session_scope() as session:
        application = session.get(Application, uuid.UUID(application_id))
        assert application is not None
        application.follow_up_at = datetime.now(UTC) - timedelta(minutes=1)

    transport = FakeTransport([StatusUpdate("submitted")])
    with session_scope() as session:
        checked = check_due_submissions(session, transport=transport)
        assert [item.id for item in checked] == [submission.id]
        stored = session.get(Submission, submission.id)
        assert stored is not None
        assert stored.last_checked_at is not None
        application = session.get(Application, uuid.UUID(application_id))
        assert application is not None
        assert application.follow_up_at > datetime.now(UTC)


def test_submission_api_enforces_authorisation(client: TestClient) -> None:
    user_id, _, application_id = _seed("submit-api@example.com")
    payload = _payload()
    transport = FakeTransport()
    client.app.dependency_overrides[get_submission_transport] = lambda: transport
    try:
        denied = client.post(
            f"/applications/{application_id}/submission/execute",
            headers=_headers(user_id),
            json={"payload": payload},
        )
        assert denied.status_code == 403

        approved = client.post(
            f"/applications/{application_id}/submission/authorize",
            headers=_headers(user_id),
            json={"payload": payload},
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["approved"] is True

        executed = client.post(
            f"/applications/{application_id}/submission/execute",
            headers=_headers(user_id),
            json={"payload": payload},
        )
        assert executed.status_code == 200, executed.text
        assert executed.json()["reference"] == "REF-123"

        listed = client.get(
            f"/applications/{application_id}/submissions", headers=_headers(user_id)
        )
        assert listed.status_code == 200
        assert len(listed.json()) == 1
        assert listed.json()[0]["payload"] == payload
    finally:
        client.app.dependency_overrides.clear()
