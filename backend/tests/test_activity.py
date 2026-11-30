"""Activity centre aggregation and scheduler mutation tests (issue #59)."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.api.workflows import require_workflow_admin
from app.db import session_scope
from app.main import create_app
from app.models.analysis import JobAnalysis
from app.models.application import Application, Submission, SubmissionAuthorization
from app.models.cv_document import CvDocument
from app.models.employer import Employer
from app.models.job import Job
from app.models.matching import JobMatch
from app.models.outreach import CoverLetter, SuggestedAnswer
from app.models.saved_job import SavedJob
from app.models.task import TaskExecution
from app.models.user import User
from app.models.workflow import (
    SchedulerHeartbeat,
    SchedulerLease,
    WorkflowDefinition,
    WorkflowExecution,
)
from app.scheduler.service import LEASE_NAME, get_workflow_definition
from app.security import create_access_token, hash_password


@pytest.fixture(scope="session")
def client(engine) -> TestClient:
    return TestClient(create_app())


def _reset_activity_state() -> None:
    with session_scope() as session:
        session.execute(delete(WorkflowExecution))
        session.execute(delete(SchedulerHeartbeat))
        session.execute(delete(TaskExecution))
        for definition in session.query(WorkflowDefinition).all():
            definition.enabled = True
            definition.last_run_at = None
        lease = session.get(SchedulerLease, LEASE_NAME)
        if lease is None:
            session.add(SchedulerLease(name=LEASE_NAME))
        else:
            lease.holder = None
            lease.expires_at = None
            lease.renewed_at = None
        session.flush()


@pytest.fixture(autouse=True)
def activity_state(engine) -> Iterator[None]:
    _reset_activity_state()
    yield
    _reset_activity_state()


def _create_user(email: str) -> uuid.UUID:
    with session_scope() as session:
        user = User(email=email, password_hash=hash_password("correct-horse-battery"))
        session.add(user)
        session.flush()
        return user.id


def _auth(user_id: uuid.UUID) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id)}"}


def test_activity_counters_match_database_records(client: TestClient) -> None:
    marker = uuid.uuid4().hex
    user_id = _create_user(f"activity-{marker}@example.com")
    with session_scope() as session:
        employer = Employer(
            created_by=user_id,
            name=f"Employer {marker}",
            career_url=f"https://example.com/{marker}",
            normalized_url=f"example.com/{marker}",
            monitoring_status="active",
        )
        session.add(employer)
        session.flush()
        now = datetime.now(UTC)
        job = Job(
            employer_id=employer.id,
            created_by=user_id,
            title="Platform Engineer",
            source_url=f"https://example.com/{marker}/job",
            dedupe_key=f"job-{marker}",
            first_seen_at=now,
            last_seen_at=now,
            status="analysed",
            description="Build reliable systems",
            feed_metadata="{}",
        )
        session.add(job)
        session.flush()
        job_id = job.id
        session.add(
            JobAnalysis(
                job_id=job_id,
                created_by=user_id,
                content_hash=f"analysis-{marker}",
                verified_fields="{}",
                structured_analysis="{}",
            )
        )
        session.add(
            JobMatch(
                job_id=job_id,
                created_by=user_id,
                score=80,
                display_score=80,
                prominence_cap=80,
                breakdown="{}",
                source_hash=f"match-{marker}",
            )
        )
        session.add(SavedJob(user_id=user_id, job_id=job_id))
        session.add(
            CvDocument(
                user_id=user_id,
                job_id=job_id,
                version=1,
                content_hash=f"cv-{marker}",
                content="CV",
                approved=True,
                approved_at=now,
            )
        )
        session.add(
            CoverLetter(
                user_id=user_id,
                job_id=job_id,
                version=1,
                content_hash=f"letter-{marker}",
                content="Letter",
                approved=True,
                approved_at=now,
            )
        )
        session.add(
            SuggestedAnswer(
                user_id=user_id,
                job_id=job_id,
                question="Why?",
                question_hash=f"answer-{marker}",
                answer="Because",
                confirmed=True,
                confirmed_at=now,
            )
        )
        application = Application(user_id=user_id, job_id=job_id, state="submitted")
        session.add(application)
        session.flush()
        authorization = SubmissionAuthorization(
            application_id=application.id,
            user_id=user_id,
            payload_hash=f"auth-{marker}",
        )
        session.add(authorization)
        session.flush()
        session.add(
            Submission(
                application_id=application.id,
                authorization_id=authorization.id,
                user_id=user_id,
                payload="{}",
                reference=f"ref-{marker}",
                confirmation="ok",
                transport="manual",
                status="submitted",
                submitted_at=now,
            )
        )

    response = client.get("/activity", headers=_auth(user_id))

    assert response.status_code == 200
    assert response.json()["counters"] == {
        "discovered": 1,
        "analysed": 1,
        "matched": 1,
        "saved": 1,
        "prepared": 1,
        "submitted": 1,
    }


def test_activity_reports_scheduler_state_failures_retries_and_history(
    client: TestClient,
) -> None:
    user_id = _create_user(f"activity-state-{uuid.uuid4().hex}@example.com")
    now = datetime.now(UTC)
    with session_scope() as session:
        definition = get_workflow_definition(session, "discovery")
        assert definition is not None
        definition.enabled = False
        definition.last_run_at = now - timedelta(hours=1)
        lease = session.get(SchedulerLease, LEASE_NAME)
        assert lease is not None
        lease.holder = "worker-a"
        lease.expires_at = now + timedelta(minutes=5)
        lease.renewed_at = now
        session.add(
            SchedulerHeartbeat(
                instance_id="worker-a",
                workflow_name="discovery",
                status="leader",
                detail='{"cron": "0 */3 * * *"}',
                observed_at=now,
                next_run_at=now + timedelta(hours=3),
            )
        )
        session.add(
            WorkflowExecution(
                workflow_name="discovery",
                instance_id="worker-a",
                trigger="scheduled",
                status="failed",
                idempotency_key=f"failed-{uuid.uuid4().hex}",
                scheduled_at=now - timedelta(hours=3),
                started_at=now - timedelta(hours=3),
                finished_at=now - timedelta(hours=2),
                attempts=3,
                error="workflow boom",
            )
        )
        session.add(
            WorkflowExecution(
                workflow_name="discovery",
                instance_id="worker-a",
                trigger="scheduled",
                status="retrying",
                idempotency_key=f"retry-{uuid.uuid4().hex}",
                scheduled_at=now,
                started_at=now,
                attempts=2,
            )
        )
        session.add(
            WorkflowExecution(
                workflow_name="discovery",
                instance_id="worker-a",
                trigger="manual",
                status="success",
                idempotency_key=f"success-{uuid.uuid4().hex}",
                scheduled_at=now,
                started_at=now,
                finished_at=now,
                attempts=1,
                result='{"ok": true}',
            )
        )
        session.add(
            TaskExecution(
                idempotency_key=f"task-{uuid.uuid4().hex}",
                task_name="discovery.run",
                state="failed",
                attempts=2,
                error="task boom",
                completed_at=now,
            )
        )

    response = client.get("/activity", headers=_auth(user_id))

    assert response.status_code == 200
    payload = response.json()
    assert payload["scheduler"]["status"] == "running"
    assert payload["scheduler"]["leader"] == "worker-a"
    assert payload["scheduler"]["last_heartbeat_at"] is not None
    assert payload["scheduler"]["running"] == ["discovery"]
    assert payload["scheduler"]["paused"] == ["discovery"]
    workflow = next(item for item in payload["workflows"] if item["name"] == "discovery")
    assert workflow["enabled"] is False
    assert workflow["last_run_at"] is not None
    assert workflow["next_run_at"] is not None
    assert payload["failures"]["total"] == 2
    assert {item["source"] for item in payload["failures"]["recent"]} == {"workflow", "task"}
    assert payload["retries"]["total"] == 2
    assert len(payload["history"]) == 3
    assert any(item["result"] == {"ok": True} for item in payload["history"])


def test_pause_resume_and_manual_trigger_mutate_scheduler_state_safely(
    client: TestClient,
) -> None:
    user_id = _create_user(f"activity-admin-{uuid.uuid4().hex}@example.com")
    client.app.dependency_overrides[require_workflow_admin] = lambda: SimpleNamespace(
        id=user_id, email="admin@example.com", is_active=True
    )
    headers = _auth(user_id)
    try:
        paused = client.post("/workflows/discovery/pause", headers=headers)
        rejected = client.post("/workflows/discovery/trigger", headers=headers)
        resumed = client.post("/workflows/discovery/resume", headers=headers)
        triggered = client.post("/workflows/discovery/trigger", headers=headers)
    finally:
        client.app.dependency_overrides.clear()

    assert paused.status_code == 200
    assert paused.json()["enabled"] is False
    assert rejected.status_code == 400
    assert "disabled" in rejected.json()["detail"]
    assert resumed.status_code == 200
    assert resumed.json()["enabled"] is True
    assert triggered.status_code == 200
    with session_scope() as session:
        execution = (
            session.query(WorkflowExecution)
            .filter(WorkflowExecution.workflow_name == "discovery")
            .one()
        )
    assert execution.trigger == "manual"
    assert execution.status == "success"


def test_activity_requires_authentication(client: TestClient) -> None:
    assert client.get("/activity").status_code == 401
