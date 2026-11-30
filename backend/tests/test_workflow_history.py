"""Workflow execution history, retries, and idempotency tests (issue #58)."""

import json
import logging
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.api.workflows import require_workflow_admin
from app.db import get_engine, session_scope
from app.main import create_app
from app.models.user import User
from app.models.workflow import (
    SchedulerHeartbeat,
    SchedulerLease,
    WorkflowDefinition,
    WorkflowExecution,
)
from app.scheduler import service as scheduler_service
from app.scheduler.service import (
    DEFAULT_WORKFLOWS,
    LEASE_NAME,
    execute_workflow,
    get_workflow_definition,
    list_workflow_executions,
    retry_policy,
)
from app.security import create_access_token, hash_password


@pytest.fixture(scope="session")
def client(engine) -> Iterator[TestClient]:
    yield TestClient(create_app())


def _reset() -> None:
    with session_scope() as session:
        session.execute(delete(WorkflowExecution))
        session.execute(delete(SchedulerHeartbeat))
        for name, cron, description in DEFAULT_WORKFLOWS:
            definition = get_workflow_definition(session, name)
            if definition is None:
                session.add(
                    WorkflowDefinition(name=name, cron=cron, description=description, enabled=True)
                )
                continue
            definition.cron = cron
            definition.enabled = True
            definition.last_run_at = None
        lease = session.scalar(select(SchedulerLease).where(SchedulerLease.name == LEASE_NAME))
        if lease is None:
            session.add(SchedulerLease(name=LEASE_NAME))
        else:
            lease.holder = None
            lease.expires_at = None
            lease.renewed_at = None


@pytest.fixture(autouse=True)
def history_state(engine) -> Iterator[None]:
    _reset()
    yield
    _reset()


def _now() -> datetime:
    return datetime(2026, 1, 1, 3, 1, tzinfo=UTC)


def _open_session() -> Session:
    return Session(get_engine(), expire_on_commit=False)


def _prepare_discovery(session: Session) -> WorkflowDefinition:
    definition = get_workflow_definition(session, "discovery")
    assert definition is not None
    definition.last_run_at = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    session.flush()
    return definition


def test_retry_policy_matches_queue_retry_strategy() -> None:
    assert retry_policy() == (5, 1.0, 2.0)


def test_retry_exhaustion_records_failure_reason_and_history(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(scheduler_service, "retry_policy", lambda: (3, 0.0, 1.0))
    monkeypatch.setattr(scheduler_service.time, "sleep", lambda _delay: None)
    calls: list[int] = []

    def failing(_session, _now) -> dict[str, bool]:
        calls.append(1)
        raise RuntimeError("step exploded")

    session = _open_session()
    try:
        definition = _prepare_discovery(session)
        with caplog.at_level(logging.ERROR, logger="app.scheduler.service"):
            with pytest.raises(RuntimeError, match="step exploded"):
                execute_workflow(
                    session, definition, _now(), "failure-instance", {"discovery": failing}
                )
    finally:
        session.commit()
        session.close()

    assert len(calls) == 3
    with session_scope() as check:
        executions = list_workflow_executions(check, workflow_name="discovery")
        assert len(executions) == 1
        execution = executions[0]
        assert execution.status == "failed"
        assert execution.error == "step exploded"
        assert execution.attempts == 3
        assert execution.finished_at is not None
        assert execution.result is None
        heartbeats = [
            item
            for item in check.scalars(
                select(SchedulerHeartbeat).where(
                    SchedulerHeartbeat.instance_id == "failure-instance"
                )
            ).all()
            if item.status == "failed"
        ]
        assert len(heartbeats) == 1
        assert "step exploded" in (heartbeats[0].detail or "")
    assert '"event": "workflow.execution.failed"' in caplog.text


def test_rerun_after_failure_reuses_execution_and_does_not_duplicate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scheduler_service, "retry_policy", lambda: (1, 0.0, 1.0))
    calls: list[str] = []
    result = {"workflow": "discovery", "ok": True}

    def failing(_session, _now) -> dict[str, bool]:
        calls.append("failed")
        raise RuntimeError("temporary")

    def succeeding(_session, _now) -> dict[str, object]:
        calls.append("succeeded")
        return result

    session = _open_session()
    try:
        definition = _prepare_discovery(session)
        with pytest.raises(RuntimeError, match="temporary"):
            execute_workflow(
                session, definition, _now(), "retry-instance", {"discovery": failing}
            )
    finally:
        session.commit()
        session.close()

    with session_scope() as check:
        failed = list_workflow_executions(check, workflow_name="discovery")
        assert len(failed) == 1
        execution_id = failed[0].id
        assert failed[0].status == "failed"

    session = _open_session()
    try:
        definition = _prepare_discovery(session)
        first = execute_workflow(
            session, definition, _now(), "retry-instance", {"discovery": succeeding}
        )
        second = execute_workflow(
            session, definition, _now(), "retry-instance", {"discovery": succeeding}
        )
    finally:
        session.commit()
        session.close()

    assert first == second == result
    assert calls == ["failed", "succeeded"]
    with session_scope() as check:
        executions = list_workflow_executions(check, workflow_name="discovery")
        assert len(executions) == 1
        execution = check.get(WorkflowExecution, execution_id)
        assert execution is not None
        assert execution.status == "success"
        assert execution.attempts == 2
        assert json.loads(execution.result or "{}") == result


def test_failed_step_rolls_back_partial_database_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scheduler_service, "retry_policy", lambda: (2, 0.0, 1.0))
    marker = f"partial-{uuid.uuid4().hex}@example.com"
    calls: list[int] = []

    def handler(session, _now) -> dict[str, int]:
        calls.append(1)
        if len(calls) == 1:
            session.add(User(email=marker, password_hash=hash_password("temporary")))
            session.flush()
            raise RuntimeError("partial failure")
        count = session.scalar(select(func.count()).select_from(User).where(User.email == marker))
        return {"users": int(count or 0)}

    session = _open_session()
    try:
        definition = _prepare_discovery(session)
        result = execute_workflow(
            session, definition, _now(), "partial-instance", {"discovery": handler}
        )
    finally:
        session.commit()
        session.close()

    assert result == {"users": 0}
    assert len(calls) == 2
    with session_scope() as check:
        assert (
            check.scalar(select(func.count()).select_from(User).where(User.email == marker)) == 0
        )
        execution = list_workflow_executions(check, workflow_name="discovery")[0]
        assert execution.status == "success"
        assert execution.attempts == 2


def test_manual_trigger_records_manual_execution_history(client: TestClient) -> None:
    email = f"history-{uuid.uuid4().hex}@example.com"
    with session_scope() as session:
        user = User(email=email, password_hash=hash_password("correct-horse-battery"))
        session.add(user)
        session.flush()
        user_id = user.id
    client.app.dependency_overrides[require_workflow_admin] = lambda: SimpleNamespace(
        id=user_id, email=email, is_active=True
    )
    try:
        response = client.post(
            "/workflows/discovery/trigger",
            headers={"Authorization": f"Bearer {create_access_token(user_id)}"},
        )
    finally:
        client.app.dependency_overrides.clear()

    assert response.status_code == 200
    with session_scope() as session:
        execution = list_workflow_executions(session, workflow_name="discovery")[0]
        assert execution.trigger == "manual"
        assert execution.status == "success"
        assert execution.instance_id == f"api:{user_id}"
