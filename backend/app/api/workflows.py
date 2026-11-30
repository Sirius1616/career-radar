"""Workflow definition, heartbeat, and manual trigger APIs."""

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.api.auth import get_current_user
from app.config import Settings, get_settings
from app.db import session_scope
from app.models.user import User
from app.models.workflow import WorkflowDefinition
from app.scheduler.service import (
    list_heartbeats,
    list_workflow_definitions,
    next_run_after,
    trigger_workflow,
    update_workflow_definition,
)
from app.services.audit import SecurityEventType, client_ip, record_security_event

router = APIRouter(prefix="/workflows", tags=["workflows"])


class WorkflowOut(BaseModel):
    name: str
    cron: str
    enabled: bool
    description: str | None
    last_run_at: datetime | None
    next_run_at: datetime | None


class WorkflowUpdate(BaseModel):
    cron: str | None = None
    enabled: bool | None = None


class TriggerOut(BaseModel):
    workflow: str
    requested_at: datetime
    result: dict[str, Any]


class HeartbeatOut(BaseModel):
    id: str
    instance_id: str
    workflow_name: str | None
    status: str
    detail: str | None
    observed_at: datetime
    next_run_at: datetime | None


def require_workflow_admin(
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> User:
    allowed = {
        item.strip().lower() for item in settings.scheduler_admin_emails.split(",") if item.strip()
    }
    if allowed:
        if user.email.lower() not in allowed:
            raise HTTPException(status_code=403, detail="Workflow administration forbidden")
    elif settings.environment.lower() == "production":
        raise HTTPException(status_code=403, detail="Workflow administration is not configured")
    return user


def _workflow_out(definition: WorkflowDefinition, now: datetime) -> WorkflowOut:
    return WorkflowOut(
        name=definition.name,
        cron=definition.cron,
        enabled=definition.enabled,
        description=definition.description,
        last_run_at=definition.last_run_at,
        next_run_at=next_run_after(definition, now),
    )


@router.get("", response_model=list[WorkflowOut])
def list_workflows(_user: User = Depends(require_workflow_admin)) -> list[WorkflowOut]:
    now = datetime.now(UTC)
    with session_scope() as session:
        return [_workflow_out(definition, now) for definition in list_workflow_definitions(session)]


@router.get("/heartbeats", response_model=list[HeartbeatOut])
def workflow_heartbeats(
    _user: User = Depends(require_workflow_admin),
) -> list[HeartbeatOut]:
    with session_scope() as session:
        return [
            HeartbeatOut(
                id=str(item.id),
                instance_id=item.instance_id,
                workflow_name=item.workflow_name,
                status=item.status,
                detail=item.detail,
                observed_at=item.observed_at,
                next_run_at=item.next_run_at,
            )
            for item in list_heartbeats(session)
        ]


def _updated_workflow(
    name: str,
    *,
    cron: str | None = None,
    enabled: bool | None = None,
    user: User,
    http_request: Request,
) -> WorkflowOut:
    now = datetime.now(UTC)
    with session_scope() as session:
        try:
            definition = update_workflow_definition(session, name, cron=cron, enabled=enabled)
        except ValueError as error:
            status = 404 if str(error) == "Workflow not found" else 400
            raise HTTPException(status_code=status, detail=str(error)) from error
        record_security_event(
            session,
            event_type=SecurityEventType.WORKFLOW_UPDATED,
            actor_id=user.id,
            subject=name,
            detail={"cron": cron, "enabled": enabled},
            ip_address=client_ip(http_request),
        )
        return _workflow_out(definition, now)


@router.patch("/{name}", response_model=WorkflowOut)
def update_workflow(
    name: str,
    request: WorkflowUpdate,
    http_request: Request,
    user: User = Depends(require_workflow_admin),
) -> WorkflowOut:
    return _updated_workflow(
        name,
        cron=request.cron,
        enabled=request.enabled,
        user=user,
        http_request=http_request,
    )


@router.post("/{name}/pause", response_model=WorkflowOut)
def pause_workflow(
    name: str,
    http_request: Request,
    user: User = Depends(require_workflow_admin),
) -> WorkflowOut:
    return _updated_workflow(
        name, enabled=False, user=user, http_request=http_request
    )


@router.post("/{name}/resume", response_model=WorkflowOut)
def resume_workflow(
    name: str,
    http_request: Request,
    user: User = Depends(require_workflow_admin),
) -> WorkflowOut:
    return _updated_workflow(
        name, enabled=True, user=user, http_request=http_request
    )


@router.post("/{name}/trigger", response_model=TriggerOut)
def trigger(
    name: str,
    http_request: Request,
    user: User = Depends(require_workflow_admin),
) -> TriggerOut:
    requested_at = datetime.now(UTC)
    with session_scope() as session:
        try:
            result = trigger_workflow(session, name, requested_at, instance_id=f"api:{user.id}")
        except ValueError as error:
            status = 404 if str(error) == "Workflow not found" else 400
            raise HTTPException(status_code=status, detail=str(error)) from error
        record_security_event(
            session,
            event_type=SecurityEventType.WORKFLOW_TRIGGERED,
            actor_id=user.id,
            subject=name,
            detail={"requested_at": requested_at.isoformat()},
            ip_address=client_ip(http_request),
        )
        return TriggerOut(workflow=name, requested_at=requested_at, result=result)
