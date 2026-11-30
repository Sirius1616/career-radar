"""Security event helpers and request identity."""

import json
from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session

from app.models.security import SecurityEvent


class SecurityEventType:
    LOGIN_SUCCESS = "login.success"
    LOGIN_FAILED = "login.failed"
    REGISTER_SUCCESS = "register.success"
    SUBMISSION_EXECUTED = "submission.executed"
    WORKFLOW_UPDATED = "workflow.updated"
    WORKFLOW_TRIGGERED = "workflow.triggered"
    RATE_LIMIT_EXCEEDED = "rate_limit.exceeded"


def client_ip(request: Request) -> str | None:
    if request.client is None:
        return None
    return request.client.host


def record_security_event(
    session: Session,
    *,
    event_type: str,
    actor_id: Any = None,
    subject: str | None = None,
    detail: dict[str, Any] | None = None,
    ip_address: str | None = None,
) -> SecurityEvent:
    event = SecurityEvent(
        event_type=event_type,
        actor_id=actor_id,
        subject=subject,
        detail=json.dumps(detail, default=str, sort_keys=True) if detail is not None else None,
        ip_address=ip_address,
    )
    session.add(event)
    session.flush()
    return event
