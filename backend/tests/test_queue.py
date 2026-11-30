"""PostgreSQL-backed Procrastinate queue integration tests (issue #56)."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import procrastinate
import pytest
from sqlalchemy import select, text

from app.db import get_engine, session_scope
from app.models.task import TaskExecution
from app.queue import (
    HANDLERS,
    TASK_NAME,
    enqueue_task,
    get_queue_app,
    register_handler,
    reset_queue_app_cache,
    run_pending_tasks,
)


def _execution(key: str) -> TaskExecution | None:
    with session_scope() as session:
        return session.scalar(
            select(TaskExecution).where(TaskExecution.idempotency_key == key)
        )


@pytest.fixture(scope="module", autouse=True)
def queue_app(engine) -> Iterator[None]:
    reset_queue_app_cache()
    yield
    reset_queue_app_cache()


def test_enqueued_task_runs_once_per_idempotency_key() -> None:
    name = f"handler-{uuid.uuid4().hex}"
    key = f"once-{uuid.uuid4().hex}"
    payload = {"value": 42}
    calls: list[dict] = []

    @register_handler(name)
    def handler(item: dict) -> dict:
        calls.append(item)
        return {"processed": item["value"]}

    first = enqueue_task(name, payload, idempotency_key=key)
    second = enqueue_task(name, payload, idempotency_key=key)
    assert first == second

    run_pending_tasks()

    assert calls == [payload]
    execution = _execution(key)
    assert execution is not None
    assert execution.state == "completed"
    assert execution.attempts == 1
    assert execution.result == '{"processed": 42}'
    assert execution.completed_at is not None

    enqueue_task(name, payload, idempotency_key=key)
    run_pending_tasks()
    assert calls == [payload]
    HANDLERS.pop(name, None)


def test_failed_task_retries_with_backoff() -> None:
    name = f"flaky-{uuid.uuid4().hex}"
    key = f"retry-{uuid.uuid4().hex}"
    attempts: list[int] = []

    @register_handler(name)
    def handler(payload: dict) -> dict:
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("temporary failure")
        return {"ok": True}

    enqueue_task(name, {"value": 1}, idempotency_key=key)
    run_pending_tasks()

    execution = _execution(key)
    assert execution is not None
    assert execution.state == "failed"
    assert execution.attempts == 1
    assert execution.error == "temporary failure"

    strategy = get_queue_app().tasks[TASK_NAME].retry_strategy
    assert isinstance(strategy, procrastinate.RetryStrategy)
    assert strategy.max_attempts == 5
    assert strategy.exponential_wait > 0

    with get_engine().connect() as connection:
        scheduled = connection.execute(
            text(
                "SELECT scheduled_at FROM procrastinate_jobs "
                "WHERE queueing_lock = :lock ORDER BY id DESC LIMIT 1"
            ),
            {"lock": f"idem:{key}"},
        ).scalar_one()
        now = datetime.now(UTC)
        if scheduled.tzinfo is None:
            now = now.replace(tzinfo=None)
        assert scheduled > now
        connection.execute(
            text(
                "UPDATE procrastinate_jobs SET scheduled_at = now() "
                "WHERE queueing_lock = :lock"
            ),
            {"lock": f"idem:{key}"},
        )
        connection.commit()

    run_pending_tasks()

    execution = _execution(key)
    assert execution is not None
    assert execution.state == "completed"
    assert execution.attempts == 2
    assert len(attempts) == 2
    HANDLERS.pop(name, None)


def test_pending_job_resumes_with_a_new_worker_instance() -> None:
    name = f"restart-{uuid.uuid4().hex}"
    key = f"restart-{uuid.uuid4().hex}"
    calls: list[dict] = []

    @register_handler(name)
    def handler(payload: dict) -> dict:
        calls.append(payload)
        return {"ok": True}

    enqueue_task(name, {"restart": True}, idempotency_key=key)
    reset_queue_app_cache()

    run_pending_tasks()

    assert calls == [{"restart": True}]
    execution = _execution(key)
    assert execution is not None
    assert execution.state == "completed"
    HANDLERS.pop(name, None)


def test_service_enqueue_helpers_use_durable_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import analysis, discovery, matching

    calls: list[tuple[str, dict, str]] = []

    def fake_enqueue(task: str, payload: dict, *, idempotency_key: str) -> int:
        calls.append((task, payload, idempotency_key))
        return 1

    monkeypatch.setattr(discovery, "enqueue_task", fake_enqueue)
    monkeypatch.setattr(analysis, "enqueue_task", fake_enqueue)
    monkeypatch.setattr(matching, "enqueue_task", fake_enqueue)

    user_id = uuid.uuid4()
    job_id = uuid.uuid4()
    assert discovery.enqueue_discovery(user_id) == 1
    assert analysis.enqueue_analysis(job_id) == 1
    assert matching.enqueue_matching(user_id) == 1
    assert [item[0] for item in calls] == [
        "discovery.run",
        "analysis.run",
        "matching.recompute",
    ]
    assert [item[2] for item in calls] == [
        f"discovery:{user_id}",
        f"analysis:{job_id}",
        f"matching:{user_id}",
    ]
