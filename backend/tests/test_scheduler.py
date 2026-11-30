"""Data-driven scheduler and leader lease tests (issue #57)."""

import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.api.workflows import require_workflow_admin
from app.db import session_scope
from app.main import create_app
from app.models.user import User
from app.models.workflow import (
    SchedulerHeartbeat,
    SchedulerLease,
    WorkflowDefinition,
    WorkflowExecution,
)
from app.scheduler.handlers import HANDLERS
from app.scheduler.service import (
    DEFAULT_WORKFLOWS,
    LEASE_NAME,
    acquire_lease,
    execute_workflow,
    get_workflow_definition,
    next_run_after,
    release_lease,
    run_tick,
)
from app.security import create_access_token, hash_password


@pytest.fixture(scope="session")
def client(engine) -> Iterator[TestClient]:
    yield TestClient(create_app())


def _reset_scheduler_state() -> None:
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
            definition.description = description
            definition.last_run_at = None
        lease = session.scalar(
            select(SchedulerLease).where(SchedulerLease.name == LEASE_NAME)
        )
        if lease is None:
            session.add(SchedulerLease(name=LEASE_NAME))
        else:
            lease.holder = None
            lease.expires_at = None
            lease.renewed_at = None


@pytest.fixture(autouse=True)
def scheduler_state(engine) -> Iterator[None]:
    _reset_scheduler_state()
    yield
    _reset_scheduler_state()


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def _admin_override(user_id: uuid.UUID, email: str) -> SimpleNamespace:
    return SimpleNamespace(id=user_id, email=email, is_active=True)


def _create_user(email: str) -> uuid.UUID:
    with session_scope() as session:
        user = User(email=email, password_hash=hash_password("correct-horse-battery"))
        session.add(user)
        session.flush()
        return user.id


def test_default_workflow_definitions_and_handlers_are_registered() -> None:
    with session_scope() as session:
        names = set(session.scalars(select(WorkflowDefinition.name)).all())
    assert names == {name for name, _, _ in DEFAULT_WORKFLOWS}
    assert set(HANDLERS) == {name for name, _, _ in DEFAULT_WORKFLOWS}


@pytest.mark.parametrize(
    ("name", "last_run", "before", "at"),
    [
        ("discovery", _utc(2026, 1, 1, 0), _utc(2026, 1, 1, 2, 59), _utc(2026, 1, 1, 3, 1)),
        (
            "historical_discovery",
            _utc(2026, 1, 1, 1),
            _utc(2026, 1, 2, 0, 59),
            _utc(2026, 1, 2, 1, 1),
        ),
        (
            "availability_recheck",
            _utc(2026, 1, 1, 0),
            _utc(2026, 1, 1, 11, 59),
            _utc(2026, 1, 1, 12, 1),
        ),
        (
            "sponsorship_verification",
            _utc(2026, 1, 5, 2),
            _utc(2026, 1, 12, 1, 59),
            _utc(2026, 1, 12, 2, 1),
        ),
        (
            "application_checks",
            _utc(2026, 1, 1, 3),
            _utc(2026, 1, 2, 2, 59),
            _utc(2026, 1, 2, 3, 1),
        ),
    ],
)
def test_each_workflow_runs_at_its_configured_frequency(
    name: str, last_run: datetime, before: datetime, at: datetime
) -> None:
    with session_scope() as session:
        definition = get_workflow_definition(session, name)
        assert definition is not None
        definition.last_run_at = last_run
        session.flush()
        assert next_run_after(definition, before) == before + timedelta(minutes=1)
        assert next_run_after(definition, at) <= at


def test_tick_with_fake_clock_runs_only_due_workflows() -> None:
    calls: list[tuple[str, datetime]] = []
    handlers = {
        "discovery": lambda _session, now: calls.append(("discovery", now)) or {"ok": True}
    }
    ttl = timedelta(minutes=5)
    with session_scope() as session:
        definition = get_workflow_definition(session, "discovery")
        assert definition is not None
        definition.last_run_at = _utc(2026, 1, 1, 0)
        session.flush()
        early = run_tick(
            session, "clock-instance", _utc(2026, 1, 1, 2, 59), ttl=ttl, handlers=handlers
        )
        late = run_tick(
            session, "clock-instance", _utc(2026, 1, 1, 3, 1), ttl=ttl, handlers=handlers
        )

    assert early["leader"] is True
    assert early["runs"] == []
    assert [item["workflow"] for item in late["runs"]] == ["discovery"]
    assert calls == [("discovery", _utc(2026, 1, 1, 3, 1))]


def test_double_instance_lease_executes_workflows_once() -> None:
    calls: list[str] = []
    lock = threading.Lock()
    results: dict[str, dict] = {}
    now = _utc(2026, 1, 1, 3, 1)
    barrier = threading.Barrier(2)

    def handler(_session, _now) -> dict[str, bool]:
        with lock:
            calls.append("discovery")
        return {"ok": True}

    with session_scope() as session:
        definition = get_workflow_definition(session, "discovery")
        assert definition is not None
        definition.last_run_at = _utc(2026, 1, 1, 0)
        session.flush()

    def tick(instance_id: str) -> None:
        barrier.wait()
        with session_scope() as session:
            results[instance_id] = run_tick(
                session,
                instance_id,
                now,
                ttl=timedelta(minutes=5),
                handlers={"discovery": handler},
            )

    threads = [
        threading.Thread(target=tick, args=("instance-a",)),
        threading.Thread(target=tick, args=("instance-b",)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    leaders = [name for name, result in results.items() if result["leader"]]
    assert len(leaders) == 1
    assert len(calls) == 1


def test_expired_lease_is_taken_over() -> None:
    now = _utc(2026, 1, 1, 3)
    with session_scope() as session:
        assert acquire_lease(session, "old-instance", now, timedelta(minutes=1)) is True
        assert acquire_lease(session, "new-instance", now, timedelta(minutes=1)) is False
        assert (
            acquire_lease(
                session, "new-instance", now + timedelta(minutes=2), timedelta(minutes=1)
            )
            is True
        )
        lease = session.scalar(select(SchedulerLease).where(SchedulerLease.name == LEASE_NAME))
        assert lease is not None
        assert lease.holder == "new-instance"
        release_lease(session, "new-instance")


def test_manual_trigger_matches_scheduled_result_and_persists_heartbeats(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    email = f"workflow-{uuid.uuid4().hex}@example.com"
    user_id = _create_user(email)
    result = {"workflow": "discovery", "users": 2, "queued": 2}

    def handler(_session, _now) -> dict[str, object]:
        return result

    monkeypatch.setitem(HANDLERS, "discovery", handler)
    scheduled_now = _utc(2026, 1, 1, 3, 1)
    with session_scope() as session:
        definition = get_workflow_definition(session, "discovery")
        assert definition is not None
        definition.last_run_at = _utc(2026, 1, 1, 0)
        session.flush()
        scheduled_result = execute_workflow(
            session, definition, scheduled_now, "scheduler-instance", {"discovery": handler}
        )

    client.app.dependency_overrides[require_workflow_admin] = lambda: _admin_override(
        user_id, email
    )
    try:
        response = client.post(
            "/workflows/discovery/trigger",
            headers={"Authorization": f"Bearer {create_access_token(user_id)}"},
        )
        heartbeats = client.get(
            "/workflows/heartbeats",
            headers={"Authorization": f"Bearer {create_access_token(user_id)}"},
        )
    finally:
        client.app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["result"] == scheduled_result == result
    assert heartbeats.status_code == 200
    statuses = {item["status"] for item in heartbeats.json()}
    assert {"running", "success"} <= statuses


def test_workflow_cron_and_enabled_are_configurable_via_api(
    client: TestClient,
) -> None:
    email = f"workflow-admin-{uuid.uuid4().hex}@example.com"
    user_id = _create_user(email)
    headers = {"Authorization": f"Bearer {create_access_token(user_id)}"}
    client.app.dependency_overrides[require_workflow_admin] = lambda: _admin_override(
        user_id, email
    )
    try:
        invalid = client.patch(
            "/workflows/discovery", json={"cron": "not-a-cron"}, headers=headers
        )
        updated = client.patch(
            "/workflows/discovery",
            json={"cron": "15 */6 * * *", "enabled": False},
            headers=headers,
        )
        listed = client.get("/workflows", headers=headers)
    finally:
        client.app.dependency_overrides.clear()

    assert invalid.status_code == 400
    assert updated.status_code == 200
    assert updated.json()["cron"] == "15 */6 * * *"
    assert updated.json()["enabled"] is False
    discovery = next(item for item in listed.json() if item["name"] == "discovery")
    assert discovery["cron"] == "15 */6 * * *"
    assert discovery["enabled"] is False
