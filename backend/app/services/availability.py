"""Availability re-check: cheap feed/HEAD probes keep stale vacancies out of matching."""

import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.employer import Employer
from app.models.job import Job
from app.providers.jobs import FeedError
from app.scraping import USER_AGENT, FetchError, fetch_job_content, validate_public_url
from app.services.discovery import PROVIDER_FETCHERS

CLOSED_STATUSES = ("closed", "unavailable")
AVAILABILITY_VALUES = {
    "open": "open",
    "available": "open",
    "closed": "closed",
    "unavailable": "closed",
    "unknown": "unknown",
}


class Availability(StrEnum):
    OPEN = "open"
    CLOSED = "closed"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ProbeResult:
    status: Availability
    source: str
    fingerprint: str | None = None


@dataclass
class RecheckResult:
    job_id: uuid.UUID
    title: str
    previous: Availability
    current: Availability
    source: str
    needs_reanalysis: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": str(self.job_id),
            "title": self.title,
            "previous": self.previous.value,
            "current": self.current.value,
            "source": self.source,
            "needs_reanalysis": self.needs_reanalysis,
        }


@dataclass
class RecheckReport:
    jobs_checked: int = 0
    jobs_open: int = 0
    jobs_closed: int = 0
    jobs_unknown: int = 0
    jobs_needing_reanalysis: int = 0
    results: list[RecheckResult] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "jobs_checked": self.jobs_checked,
            "jobs_open": self.jobs_open,
            "jobs_closed": self.jobs_closed,
            "jobs_unknown": self.jobs_unknown,
            "jobs_needing_reanalysis": self.jobs_needing_reanalysis,
            "results": [result.to_dict() for result in self.results],
        }


def availability_of(job: Job) -> Availability:
    if job.status in CLOSED_STATUSES:
        return Availability.CLOSED
    recorded = _metadata(job.feed_metadata).get("availability")
    if isinstance(recorded, dict):
        mapped = AVAILABILITY_VALUES.get(str(recorded.get("status", "")))
        if mapped is not None:
            return Availability(mapped)
    if job.last_checked_at is not None:
        return Availability.OPEN
    return Availability.UNKNOWN


def available_jobs(session: Session, user_id: uuid.UUID) -> list[Job]:
    return list(
        session.scalars(
            select(Job).where(
                Job.created_by == user_id, Job.status.notin_(CLOSED_STATUSES)
            )
        ).all()
    )


def _metadata(raw: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _normalise_url(url: str) -> str:
    return url.strip().rstrip("/").lower()


def _fingerprint(title: str, published_at: datetime | None, description: str) -> str:
    published = published_at.isoformat() if published_at else ""
    return hashlib.sha256(f"{title}|{published}|{description}".encode()).hexdigest()


def feed_probe(session: Session, job: Job) -> ProbeResult | None:
    employer = session.get(Employer, job.employer_id)
    if (
        employer is None
        or not employer.feed_endpoint
        or employer.ats_provider not in PROVIDER_FETCHERS
    ):
        return None
    fetcher = PROVIDER_FETCHERS[employer.ats_provider]
    try:
        feed = fetcher(employer.feed_endpoint, employer.name)
    except FeedError:
        return None
    for posting in feed.postings:
        if _normalise_url(posting.source_url) != _normalise_url(job.source_url):
            continue
        return ProbeResult(
            status=Availability.OPEN,
            source="feed",
            fingerprint=_fingerprint(
                posting.title, posting.published_at, posting.description
            ),
        )
    return ProbeResult(status=Availability.CLOSED, source="feed")


def head_probe(url: str) -> ProbeResult:
    try:
        validate_public_url(url)
    except FetchError:
        return ProbeResult(status=Availability.UNKNOWN, source="head")
    try:
        response = httpx.head(
            url, timeout=10.0, follow_redirects=False, headers={"User-Agent": USER_AGENT}
        )
    except httpx.HTTPError:
        return ProbeResult(status=Availability.UNKNOWN, source="head")
    if response.status_code in (404, 410):
        return ProbeResult(status=Availability.CLOSED, source="head")
    if 200 <= response.status_code < 400:
        return ProbeResult(status=Availability.OPEN, source="head")
    return ProbeResult(status=Availability.UNKNOWN, source="head")


def recheck_job(
    session: Session,
    job: Job,
    probe: Callable[[Session, Job], ProbeResult] | None = None,
) -> RecheckResult:
    previous = availability_of(job)
    if probe is not None:
        result = probe(session, job)
    else:
        result = feed_probe(session, job) or head_probe(job.source_url)

    needs_reanalysis = False
    if (
        result.status is Availability.OPEN
        and result.source == "feed"
        and result.fingerprint is not None
    ):
        availability_metadata = _metadata(job.feed_metadata).get("availability")
        previous_fingerprint = (
            availability_metadata.get("fingerprint")
            if isinstance(availability_metadata, dict)
            else None
        )
        if previous_fingerprint is not None and previous_fingerprint != result.fingerprint:
            try:
                fetch_job_content(job.source_url)
                needs_reanalysis = True
            except FetchError:
                result = ProbeResult(
                    status=result.status,
                    source="feed_full_fetch_failed",
                    fingerprint=result.fingerprint,
                )

    now = datetime.now(UTC)
    if result.status is Availability.CLOSED:
        job.status = "closed"
    elif result.status is Availability.OPEN and job.status in CLOSED_STATUSES:
        job.status = "new"
    job.last_checked_at = now

    metadata = _metadata(job.feed_metadata)
    metadata["availability"] = {
        "status": result.status.value,
        "checked_at": now.isoformat(),
        "source": result.source,
        "fingerprint": result.fingerprint,
        "needs_reanalysis": needs_reanalysis,
    }
    job.feed_metadata = json.dumps(metadata)
    return RecheckResult(
        job_id=job.id,
        title=job.title,
        previous=previous,
        current=result.status,
        source=result.source,
        needs_reanalysis=needs_reanalysis,
    )


def run_availability_recheck(
    session: Session, user_id: uuid.UUID, job_ids: list[uuid.UUID] | None = None
) -> RecheckReport:
    report = RecheckReport()
    statement = select(Job).where(Job.created_by == user_id)
    if job_ids is not None:
        statement = statement.where(Job.id.in_(job_ids))
    for job in session.scalars(statement).all():
        previous = availability_of(job)
        try:
            result = recheck_job(session, job)
        except (FeedError, FetchError, ValueError, httpx.HTTPError):
            result = RecheckResult(
                job_id=job.id,
                title=job.title,
                previous=previous,
                current=Availability.UNKNOWN,
                source="error",
            )
        report.jobs_checked += 1
        report.results.append(result)
        if result.current is Availability.OPEN:
            report.jobs_open += 1
        elif result.current is Availability.CLOSED:
            report.jobs_closed += 1
        else:
            report.jobs_unknown += 1
        if result.needs_reanalysis:
            report.jobs_needing_reanalysis += 1
    return report
