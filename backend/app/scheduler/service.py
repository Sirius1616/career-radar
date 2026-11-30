"""Data-driven scheduling, leader leases, and scheduler heartbeats."""

import json
import socket
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import session_scope
from app.models.workflow import SchedulerHeartbeat, SchedulerLease, WorkflowDefinition
from app.scheduler.handlers import HANDLERS, WorkflowHandler

LEASE_NAME = "scheduler"
DEFAULT_WORKFLOWS: tuple[tuple[str, str, str], ...] = (
    ("discovery", "0 */3 * * *", "Discover new postings from active employer feeds"),
    ("historical_discovery", "0 1 * * *", "Backfill discovery from historical employer feeds"),
    ("availability_recheck", "0 */12 * * *", "Recheck availability of live job postings"),
    ("sponsorship_verification", "0 2 * * 0", "Reverify sponsorship stance on tracked jobs"),
    ("application_checks", "0 3 * * *", "Check status of submitted applications"),
)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _detail(value: dict[str, Any] | str) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, default=str, sort_keys=True)


def ensure_workflow_definitions(session: Session) -> None:
    existing = set(session.scalars(select(WorkflowDefinition.name)).all())
    for name, cron, description in DEFAULT_WORKFLOWS:
        if name not in existing:
            session.add(
                WorkflowDefinition(name=name, cron=cron, description=description, enabled=True)
            )
    session.execute(
        text(
            "INSERT INTO scheduler_leases (name) VALUES (:name) "
            "ON CONFLICT (name) DO NOTHING"
        ),
        {"name": LEASE_NAME},
    )
    session.flush()


def cron_trigger(cron: str) -> CronTrigger:
    return CronTrigger.from_crontab(cron, timezone=UTC)


def next_run_after(definition: WorkflowDefinition, moment: datetime) -> datetime | None:
    baseline = definition.last_run_at or definition.created_at or moment
    baseline = _as_utc(baseline)
    moment = _as_utc(moment)
    if baseline > moment:
        return None
    return cron_trigger(definition.cron).get_next_fire_time(baseline, moment)


def get_workflow_definition(session: Session, name: str) -> WorkflowDefinition | None:
    return session.scalar(select(WorkflowDefinition).where(WorkflowDefinition.name == name))


def list_workflow_definitions(session: Session) -> list[WorkflowDefinition]:
    ensure_workflow_definitions(session)
    return list(
        session.scalars(select(WorkflowDefinition).order_by(WorkflowDefinition.name)).all()
    )


def update_workflow_definition(
    session: Session,
    name: str,
    *,
    cron: str | None = None,
    enabled: bool | None = None,
) -> WorkflowDefinition:
    definition = get_workflow_definition(session, name)
    if definition is None:
        raise ValueError("Workflow not found")
    if cron is not None:
        cron_trigger(cron)
        definition.cron = cron
    if enabled is not None:
        definition.enabled = enabled
    session.flush()
    return definition


def due_workflow_definitions(
    session: Session, now: datetime
) -> list[tuple[WorkflowDefinition, datetime]]:
    ensure_workflow_definitions(session)
    definitions = session.scalars(
        select(WorkflowDefinition).where(WorkflowDefinition.enabled.is_(True))
    ).all()
    due: list[tuple[WorkflowDefinition, datetime]] = []
    for definition in definitions:
        scheduled_at = next_run_after(definition, now)
        if scheduled_at is not None and scheduled_at <= now:
            due.append((definition, scheduled_at))
    return due


def acquire_lease(
    session: Session,
    instance_id: str,
    now: datetime,
    ttl: timedelta,
) -> bool:
    session.execute(
        text(
            "INSERT INTO scheduler_leases (name) VALUES (:name) "
            "ON CONFLICT (name) DO NOTHING"
        ),
        {"name": LEASE_NAME},
    )
    lease = session.scalar(
        select(SchedulerLease).where(SchedulerLease.name == LEASE_NAME).with_for_update()
    )
    if lease is None:
        raise RuntimeError("Scheduler lease could not be initialised")
    moment = _as_utc(now)
    if (
        lease.holder is not None
        and lease.holder != instance_id
        and lease.expires_at is not None
        and _as_utc(lease.expires_at) > moment
    ):
        return False
    lease.holder = instance_id
    lease.expires_at = moment + ttl
    lease.renewed_at = moment
    session.flush()
    return True


def release_lease(session: Session, instance_id: str) -> None:
    lease = session.scalar(
        select(SchedulerLease).where(SchedulerLease.name == LEASE_NAME).with_for_update()
    )
    if lease is None or lease.holder != instance_id:
        return
    lease.holder = None
    lease.expires_at = None
    lease.renewed_at = None
    session.flush()


def record_heartbeat(
    session: Session,
    *,
    instance_id: str,
    status: str,
    detail: dict[str, Any] | str,
    observed_at: datetime,
    workflow_name: str | None = None,
    next_run_at: datetime | None = None,
) -> SchedulerHeartbeat:
    heartbeat = SchedulerHeartbeat(
        instance_id=instance_id,
        workflow_name=workflow_name,
        status=status,
        detail=_detail(detail),
        observed_at=_as_utc(observed_at),
        next_run_at=_as_utc(next_run_at) if next_run_at is not None else None,
    )
    session.add(heartbeat)
    session.flush()
    return heartbeat


def list_heartbeats(session: Session, limit: int = 50) -> list[SchedulerHeartbeat]:
    return list(
        session.scalars(
            select(SchedulerHeartbeat)
            .order_by(SchedulerHeartbeat.observed_at.desc())
            .limit(limit)
        ).all()
    )


def execute_workflow(
    session: Session,
    definition: WorkflowDefinition,
    now: datetime,
    instance_id: str,
    handlers: dict[str, WorkflowHandler] | None = None,
) -> dict[str, Any]:
    active_handlers = handlers if handlers is not None else HANDLERS
    handler = active_handlers.get(definition.name)
    if handler is None:
        raise ValueError(f"No handler for workflow: {definition.name}")
    moment = _as_utc(now)
    scheduled_at = next_run_after(definition, moment) or moment
    effective_run_at = scheduled_at if scheduled_at <= moment else moment
    record_heartbeat(
        session,
        instance_id=instance_id,
        status="running",
        detail={"workflow": definition.name, "cron": definition.cron},
        observed_at=moment,
        workflow_name=definition.name,
        next_run_at=scheduled_at,
    )
    try:
        result = handler(session, moment)
    except Exception as error:
        record_heartbeat(
            session,
            instance_id=instance_id,
            status="failed",
            detail={"workflow": definition.name, "error": str(error)},
            observed_at=moment,
            workflow_name=definition.name,
            next_run_at=scheduled_at,
        )
        raise
    definition.last_run_at = effective_run_at
    session.flush()
    record_heartbeat(
        session,
        instance_id=instance_id,
        status="success",
        detail={"workflow": definition.name, "result": result},
        observed_at=moment,
        workflow_name=definition.name,
        next_run_at=next_run_after(definition, moment),
    )
    return result


def trigger_workflow(
    session: Session,
    name: str,
    now: datetime,
    instance_id: str,
    handlers: dict[str, WorkflowHandler] | None = None,
) -> dict[str, Any]:
    definition = get_workflow_definition(session, name)
    if definition is None:
        raise ValueError("Workflow not found")
    if not definition.enabled:
        raise ValueError("Workflow is disabled")
    return execute_workflow(session, definition, now, instance_id, handlers)


def run_tick(
    session: Session,
    instance_id: str,
    now: datetime,
    *,
    ttl: timedelta,
    handlers: dict[str, WorkflowHandler] | None = None,
) -> dict[str, Any]:
    moment = _as_utc(now)
    ensure_workflow_definitions(session)
    leader = acquire_lease(session, instance_id, moment, ttl)
    due = due_workflow_definitions(session, moment) if leader else []
    record_heartbeat(
        session,
        instance_id=instance_id,
        status="leader" if leader else "standby",
        detail={"workflows": [definition.name for definition, _ in due]},
        observed_at=moment,
    )
    if not leader:
        return {"leader": False, "runs": []}
    runs: list[dict[str, Any]] = []
    for definition, scheduled_at in due:
        try:
            result = execute_workflow(
                session, definition, moment, instance_id, handlers
            )
        except Exception as error:
            runs.append(
                {
                    "workflow": definition.name,
                    "scheduled_at": scheduled_at,
                    "status": "failed",
                    "error": str(error),
                }
            )
            continue
        runs.append(
            {
                "workflow": definition.name,
                "scheduled_at": scheduled_at,
                "status": "success",
                "result": result,
            }
        )
    return {"leader": True, "runs": runs}


class Scheduler:
    def __init__(self, settings: Settings | None = None, instance_id: str | None = None) -> None:
        self.settings = settings or get_settings()
        self.instance_id = instance_id or f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
        self._scheduler = BackgroundScheduler(timezone=UTC)
        self._scheduler.add_job(
            self.tick,
            trigger="interval",
            seconds=max(1, self.settings.scheduler_poll_seconds),
            id="workflow-tick",
            max_instances=1,
            coalesce=True,
        )

    def tick(self, now: datetime | None = None) -> dict[str, Any]:
        moment = now or datetime.now(UTC)
        with session_scope() as session:
            return run_tick(
                session,
                self.instance_id,
                moment,
                ttl=timedelta(seconds=self.settings.scheduler_lease_ttl_seconds),
            )

    def start(self) -> None:
        with session_scope() as session:
            ensure_workflow_definitions(session)
        if not self._scheduler.running:
            self._scheduler.start()

    def shutdown(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)
        with session_scope() as session:
            release_lease(session, self.instance_id)
