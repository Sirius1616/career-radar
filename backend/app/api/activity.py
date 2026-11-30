"""Activity centre API aggregating counters and workflow history."""

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.api.auth import get_current_user
from app.db import session_scope
from app.models.user import User
from app.services.activity import (
    ActivitySnapshot,
    CounterSnapshot,
    ExecutionSnapshot,
    IssueGroupSnapshot,
    IssueSnapshot,
    SchedulerSnapshot,
    WorkflowSnapshot,
    build_activity,
)

router = APIRouter(prefix="/activity", tags=["activity"])


class ActivityCountersOut(BaseModel):
    discovered: int
    analysed: int
    matched: int
    saved: int
    prepared: int
    submitted: int


class SchedulerOut(BaseModel):
    status: str
    leader: str | None
    last_heartbeat_at: datetime | None
    running: list[str]
    paused: list[str]


class WorkflowOut(BaseModel):
    name: str
    cron: str
    enabled: bool
    description: str | None
    last_run_at: datetime | None
    next_run_at: datetime | None


class IssueOut(BaseModel):
    source: str
    name: str
    status: str
    attempts: int
    error: str | None
    occurred_at: datetime | None


class IssueGroupOut(BaseModel):
    total: int
    recent: list[IssueOut]


class ExecutionOut(BaseModel):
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


class ActivityOut(BaseModel):
    generated_at: datetime
    counters: ActivityCountersOut
    scheduler: SchedulerOut
    workflows: list[WorkflowOut]
    failures: IssueGroupOut
    retries: IssueGroupOut
    history: list[ExecutionOut]


def _counters(value: CounterSnapshot) -> ActivityCountersOut:
    return ActivityCountersOut(**asdict(value))


def _scheduler(value: SchedulerSnapshot) -> SchedulerOut:
    return SchedulerOut(**asdict(value))


def _workflow(value: WorkflowSnapshot) -> WorkflowOut:
    return WorkflowOut(**asdict(value))


def _issue(value: IssueSnapshot) -> IssueOut:
    return IssueOut(**asdict(value))


def _issue_group(value: IssueGroupSnapshot) -> IssueGroupOut:
    return IssueGroupOut(total=value.total, recent=[_issue(item) for item in value.recent])


def _execution(value: ExecutionSnapshot) -> ExecutionOut:
    return ExecutionOut(**asdict(value))


def _activity(value: ActivitySnapshot) -> ActivityOut:
    return ActivityOut(
        generated_at=value.generated_at,
        counters=_counters(value.counters),
        scheduler=_scheduler(value.scheduler),
        workflows=[_workflow(item) for item in value.workflows],
        failures=_issue_group(value.failures),
        retries=_issue_group(value.retries),
        history=[_execution(item) for item in value.history],
    )


@router.get("", response_model=ActivityOut)
def activity(
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
) -> ActivityOut:
    with session_scope() as session:
        snapshot = build_activity(session, user.id, now=datetime.now(UTC), limit=limit)
    return _activity(snapshot)
