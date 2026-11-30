"""Postgres-backed Procrastinate queue with idempotent task execution."""

import json
from collections.abc import Callable
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

import procrastinate
from sqlalchemy import select, text
from sqlalchemy.inspection import inspect as sa_inspect

from app.config import get_settings
from app.db import get_engine, session_scope
from app.models.task import TaskExecution

TASK_NAME = "career_radar.run_once"
TaskHandler = Callable[[dict[str, Any]], Any]
HANDLERS: dict[str, TaskHandler] = {}


def register_handler(name: str) -> Callable[[TaskHandler], TaskHandler]:
    def decorator(func: TaskHandler) -> TaskHandler:
        HANDLERS[name] = func
        return func

    return decorator


def _conninfo(url: str) -> str:
    if not url:
        raise RuntimeError("DATABASE_URL is not configured")
    if url.startswith("postgresql+psycopg://"):
        return "postgresql://" + url.split("://", 1)[1]
    return url


def _reserve(
    session: Any, task_name: str, idempotency_key: str
) -> tuple[TaskExecution | None, bool]:
    existing = session.scalar(
        select(TaskExecution).where(TaskExecution.idempotency_key == idempotency_key)
    )
    if existing is not None and existing.state == "completed":
        return existing, False
    if existing is None:
        existing = TaskExecution(
            idempotency_key=idempotency_key,
            task_name=task_name,
            state="running",
            attempts=1,
        )
        session.add(existing)
    else:
        existing.state = "running"
        existing.task_name = task_name
        existing.attempts += 1
        existing.error = None
    session.flush()
    return existing, True


def _finish(
    idempotency_key: str, *, state: str, result: Any = None, error: str | None = None
) -> None:
    with session_scope() as session:
        execution = session.scalar(
            select(TaskExecution).where(TaskExecution.idempotency_key == idempotency_key)
        )
        if execution is None:
            return
        execution.state = state
        execution.error = error
        if state == "completed":
            execution.result = json.dumps(result, default=str) if result is not None else None
            execution.completed_at = datetime.now(UTC)


def run_once(*, task_name: str, payload: dict[str, Any], idempotency_key: str) -> Any:
    handler = HANDLERS.get(task_name)
    if handler is None:
        raise ValueError(f"Unknown task handler: {task_name}")

    with session_scope() as session:
        execution, should_run = _reserve(session, task_name, idempotency_key)
        if not should_run:
            return json.loads(execution.result) if execution and execution.result else None

    try:
        result = handler(payload)
    except Exception as error:
        _finish(idempotency_key, state="failed", error=str(error))
        raise
    _finish(idempotency_key, state="completed", result=result)
    return result


@lru_cache(maxsize=1)
def get_queue_app() -> procrastinate.App:
    connector = procrastinate.PsycopgConnector(
        conninfo=_conninfo(get_settings().database_url or "")
    )
    app = procrastinate.App(connector=connector)
    app.task(
        name=TASK_NAME,
        queue="default",
        retry=procrastinate.RetryStrategy(max_attempts=5, wait=1, exponential_wait=2),
    )(run_once)
    return app


def reset_queue_app_cache() -> None:
    get_queue_app.cache_clear()


def ensure_schema() -> None:
    if sa_inspect(get_engine()).has_table("procrastinate_jobs"):
        return
    app = get_queue_app()
    with app.open():
        try:
            app.schema_manager.apply_schema()
        except procrastinate.exceptions.ConnectorException:
            if not sa_inspect(get_engine()).has_table("procrastinate_jobs"):
                raise


def enqueue_task(task_name: str, payload: dict[str, Any], *, idempotency_key: str) -> int:
    ensure_schema()
    lock = f"idem:{idempotency_key}"
    app = get_queue_app()
    try:
        with app.open():
            return (
                app.configure_task(name=TASK_NAME, queueing_lock=lock)
                .defer(task_name=task_name, payload=payload, idempotency_key=idempotency_key)
            )
    except procrastinate.exceptions.AlreadyEnqueued:
        with get_engine().connect() as connection:
            row = connection.execute(
                text(
                    "SELECT id FROM procrastinate_jobs "
                    "WHERE queueing_lock = :lock ORDER BY id DESC LIMIT 1"
                ),
                {"lock": lock},
            ).first()
        return int(row[0]) if row is not None else 0


def run_pending_tasks() -> None:
    ensure_schema()
    get_queue_app().run_worker(
        wait=False,
        listen_notify=False,
        queues=["default"],
        fetch_job_polling_interval=0.1,
    )
