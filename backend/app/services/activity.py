"""Activity centre aggregation over existing history tables."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, union
from sqlalchemy.orm import Session

from app.models.analysis import JobAnalysis
from app.models.application import Submission
from app.models.cv_document import CvDocument
from app.models.job import Job
from app.models.matching import JobMatch
from app.models.outreach import CoverLetter, SuggestedAnswer
from app.models.saved_job import SavedJob
from app.models.task import TaskExecution
from app.models.workflow import (
    SchedulerHeartbeat,
    SchedulerLease,
    WorkflowDefinition,
    WorkflowExecution,
)
from app.scheduler.service import (
    LEASE_NAME,
    list_workflow_definitions,
    list_workflow_executions,
    next_run_after,
)


@dataclass(frozen=True, slots=True)
class CounterSnapshot:
    discovered: int
    analysed: int
    matched: int
    saved: int
    prepared: int
    submitted: int


@dataclass(frozen=True, slots=True)
class SchedulerSnapshot:
    status: str
    leader: str | None
    last_heartbeat_at: datetime | None
    running: list[str]
    paused: list[str]


@dataclass(frozen=True, slots=True)
class WorkflowSnapshot:
    name: str
    cron: str
    enabled: bool
    description: str | None
    last_run_at: datetime | None
    next_run_at: datetime | None


@dataclass(frozen=True, slots=True)
class IssueSnapshot:
    source: str
    name: str
    status: str
    attempts: int
    error: str | None
    occurred_at: datetime | None


@dataclass(frozen=True, slots=True)
class IssueGroupSnapshot:
    total: int
    recent: list[IssueSnapshot]


@dataclass(frozen=True, slots=True)
class ExecutionSnapshot:
    id: str
    workflow_name: str
    trigger: str
    status: str
    attempts: int
    error: str | None
    result: dict[str, Any] | None
    scheduled_at: datetime | None
    started_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True, slots=True)
class ActivitySnapshot:
    generated_at: datetime
    counters: CounterSnapshot
    scheduler: SchedulerSnapshot
    workflows: list[WorkflowSnapshot]
    failures: IssueGroupSnapshot
    retries: IssueGroupSnapshot
    history: list[ExecutionSnapshot]


def _count(session: Session, statement: Any) -> int:
    return int(session.scalar(statement) or 0)


def _workflow_issue(execution: WorkflowExecution) -> IssueSnapshot:
    return IssueSnapshot(
        source="workflow",
        name=execution.workflow_name,
        status=execution.status,
        attempts=execution.attempts,
        error=execution.error,
        occurred_at=execution.finished_at or execution.started_at,
    )


def _task_issue(execution: TaskExecution) -> IssueSnapshot:
    return IssueSnapshot(
        source="task",
        name=execution.task_name,
        status=execution.state,
        attempts=execution.attempts,
        error=execution.error,
        occurred_at=execution.completed_at or execution.created_at,
    )


def _recent(issues: list[IssueSnapshot], limit: int) -> list[IssueSnapshot]:
    epoch = datetime.min.replace(tzinfo=UTC)
    return sorted(issues, key=lambda item: item.occurred_at or epoch, reverse=True)[:limit]


def _execution_snapshot(execution: WorkflowExecution) -> ExecutionSnapshot:
    result: dict[str, Any] | None = None
    if execution.result:
        try:
            parsed = json.loads(execution.result)
        except (TypeError, ValueError):
            parsed = {}
        result = parsed if isinstance(parsed, dict) else {}
    return ExecutionSnapshot(
        id=str(execution.id),
        workflow_name=execution.workflow_name,
        trigger=execution.trigger,
        status=execution.status,
        attempts=execution.attempts,
        error=execution.error,
        result=result,
        scheduled_at=execution.scheduled_at,
        started_at=execution.started_at,
        finished_at=execution.finished_at,
    )


def _counters(session: Session, user_id: Any) -> CounterSnapshot:
    prepared_jobs = union(
        select(CvDocument.job_id).where(
            CvDocument.user_id == user_id, CvDocument.approved.is_(True)
        ),
        select(CoverLetter.job_id).where(
            CoverLetter.user_id == user_id, CoverLetter.approved.is_(True)
        ),
        select(SuggestedAnswer.job_id).where(
            SuggestedAnswer.user_id == user_id, SuggestedAnswer.confirmed.is_(True)
        ),
    ).subquery()
    return CounterSnapshot(
        discovered=_count(
            session, select(func.count()).select_from(Job).where(Job.created_by == user_id)
        ),
        analysed=_count(
            session,
            select(func.count()).select_from(JobAnalysis).where(JobAnalysis.created_by == user_id),
        ),
        matched=_count(
            session,
            select(func.count()).select_from(JobMatch).where(JobMatch.created_by == user_id),
        ),
        saved=_count(
            session, select(func.count()).select_from(SavedJob).where(SavedJob.user_id == user_id)
        ),
        prepared=_count(session, select(func.count()).select_from(prepared_jobs)),
        submitted=_count(
            session,
            select(func.count())
            .select_from(Submission)
            .where(Submission.user_id == user_id, Submission.submitted_at.is_not(None)),
        ),
    )


def _scheduler(session: Session, now: datetime) -> SchedulerSnapshot:
    lease = session.get(SchedulerLease, LEASE_NAME)
    heartbeat = session.scalar(
        select(SchedulerHeartbeat).order_by(SchedulerHeartbeat.observed_at.desc())
    )
    leader = None
    status = "standby"
    if lease is not None and lease.holder and lease.expires_at and lease.expires_at > now:
        leader = lease.holder
        status = "running"
    running = sorted(
        set(
            session.scalars(
                select(WorkflowExecution.workflow_name).where(
                    WorkflowExecution.status.in_(("running", "retrying"))
                )
            ).all()
        )
    )
    paused = sorted(
        session.scalars(
            select(WorkflowDefinition.name).where(WorkflowDefinition.enabled.is_(False))
        ).all()
    )
    return SchedulerSnapshot(
        status=status,
        leader=leader,
        last_heartbeat_at=heartbeat.observed_at if heartbeat is not None else None,
        running=running,
        paused=paused,
    )


def _workflows(session: Session, now: datetime) -> list[WorkflowSnapshot]:
    return [
        WorkflowSnapshot(
            name=definition.name,
            cron=definition.cron,
            enabled=bool(definition.enabled),
            description=definition.description,
            last_run_at=definition.last_run_at,
            next_run_at=next_run_after(definition, now),
        )
        for definition in list_workflow_definitions(session)
    ]


def _failures(session: Session, limit: int) -> IssueGroupSnapshot:
    total = _count(
        session,
        select(func.count())
        .select_from(WorkflowExecution)
        .where(WorkflowExecution.status == "failed"),
    ) + _count(
        session,
        select(func.count()).select_from(TaskExecution).where(TaskExecution.state == "failed"),
    )
    workflow_rows = session.scalars(
        select(WorkflowExecution)
        .where(WorkflowExecution.status == "failed")
        .order_by(WorkflowExecution.finished_at.desc().nullslast())
        .limit(limit)
    ).all()
    task_rows = session.scalars(
        select(TaskExecution)
        .where(TaskExecution.state == "failed")
        .order_by(TaskExecution.completed_at.desc().nullslast())
        .limit(limit)
    ).all()
    return IssueGroupSnapshot(
        total=total,
        recent=_recent(
            [_workflow_issue(item) for item in workflow_rows]
            + [_task_issue(item) for item in task_rows],
            limit,
        ),
    )


def _retries(session: Session, limit: int) -> IssueGroupSnapshot:
    total = _count(
        session,
        select(func.count())
        .select_from(WorkflowExecution)
        .where(WorkflowExecution.status == "retrying"),
    ) + _count(
        session,
        select(func.count()).select_from(TaskExecution).where(TaskExecution.attempts > 1),
    )
    workflow_rows = session.scalars(
        select(WorkflowExecution)
        .where(WorkflowExecution.status == "retrying")
        .order_by(WorkflowExecution.started_at.desc())
        .limit(limit)
    ).all()
    task_rows = session.scalars(
        select(TaskExecution)
        .where(TaskExecution.attempts > 1)
        .order_by(TaskExecution.completed_at.desc().nullslast())
        .limit(limit)
    ).all()
    return IssueGroupSnapshot(
        total=total,
        recent=_recent(
            [_workflow_issue(item) for item in workflow_rows]
            + [_task_issue(item) for item in task_rows],
            limit,
        ),
    )


def build_activity(
    session: Session, user_id: Any, *, now: datetime | None = None, limit: int = 50
) -> ActivitySnapshot:
    moment = now or datetime.now(UTC)
    return ActivitySnapshot(
        generated_at=moment,
        counters=_counters(session, user_id),
        scheduler=_scheduler(session, moment),
        workflows=_workflows(session, moment),
        failures=_failures(session, limit),
        retries=_retries(session, limit),
        history=[
            _execution_snapshot(item)
            for item in list_workflow_executions(session, limit=limit)
        ],
    )
