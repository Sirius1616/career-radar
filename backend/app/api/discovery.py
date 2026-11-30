"""Manual discovery triggers — scheduled runs call the same service functions."""

import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator

from app.api.auth import get_current_user
from app.api.preferences import get_preferences_for_user
from app.db import session_scope
from app.models.user import User
from app.services.discovery import DiscoveryReport, LookbackWindow, run_discovery

router = APIRouter(prefix="/discovery", tags=["discovery"])

LookbackPreset = Literal["24h", "7d", "14d", "30d", "90d"]


class DiscoveryReportOut(BaseModel):
    employers_processed: int
    employers_failed: list[str]
    postings_seen: int
    jobs_new: int
    jobs_deduplicated: int
    window_label: str = "all"
    window_start: str | None = None
    window_end: str | None = None


class DiscoveryRunIn(BaseModel):
    preset: LookbackPreset | None = None
    start: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    end: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")

    @model_validator(mode="after")
    def validate_window(self) -> "DiscoveryRunIn":
        if self.preset is not None and (self.start or self.end):
            raise ValueError("use a preset or a custom range, not both")
        if (self.start is None) != (self.end is None):
            raise ValueError("custom lookback requires start and end")
        if self.start and self.end and self.start > self.end:
            raise ValueError("start must not be after end")
        for value in (self.start, self.end):
            if value is not None:
                try:
                    date.fromisoformat(value)
                except ValueError as exc:
                    raise ValueError("start and end must be valid ISO dates") from exc
        return self

    def window(self) -> LookbackWindow:
        if self.preset:
            return LookbackWindow.from_preset(self.preset)
        if self.start:
            return LookbackWindow.from_dates(self.start, self.end)
        return LookbackWindow()


def _resolved_window(payload: DiscoveryRunIn | None, user_id: uuid.UUID) -> LookbackWindow:
    if payload is not None:
        return payload.window()
    return LookbackWindow.from_preferences(get_preferences_for_user(str(user_id)))


@router.post("/run", response_model=DiscoveryReportOut)
def trigger_discovery(
    payload: DiscoveryRunIn | None = None, user: User = Depends(get_current_user)
) -> DiscoveryReportOut:
    with session_scope() as session:
        window = _resolved_window(payload, user.id)
        report: DiscoveryReport = run_discovery(session, user.id, window)
        return DiscoveryReportOut(**report.to_dict())


@router.post("/employers/{employer_id}/run", response_model=DiscoveryReportOut)
def trigger_employer_discovery(
    employer_id: uuid.UUID,
    payload: DiscoveryRunIn | None = None,
    user: User = Depends(get_current_user),
) -> DiscoveryReportOut:
    from app.models.employer import Employer
    from app.providers.jobs import FeedError
    from app.services.discovery import run_discovery_for_employer

    with session_scope() as session:
        employer = session.get(Employer, employer_id)
        if employer is None or employer.created_by != user.id:
            raise HTTPException(status_code=404, detail="Employer not found")
        window = _resolved_window(payload, user.id)
        try:
            new_jobs, duplicates = run_discovery_for_employer(session, employer, window)
        except FeedError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        report = DiscoveryReport(
            employers_processed=1,
            postings_seen=len(new_jobs) + duplicates,
            jobs_new=len(new_jobs),
            jobs_deduplicated=duplicates,
            window_label=window.label,
            window_start=window.start.isoformat() if window.start else None,
            window_end=window.end.isoformat() if window.end else None,
        )
        return DiscoveryReportOut(**report.to_dict())
