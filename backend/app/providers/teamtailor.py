"""Teamtailor public jobs.json feed client."""

from typing import Any

from app.providers.jobs import (
    FeedResponse,
    JobPosting,
    as_text,
    fetch_json,
    now_utc,
    optional_text,
    parse_iso,
)


def _location(job: dict[str, Any]) -> str | None:
    value = job.get("location")
    if isinstance(value, dict):
        return optional_text(value.get("name") or value.get("city"))
    return optional_text(value)


def fetch_teamtailor(feed_endpoint: str, employer_name: str) -> FeedResponse:
    fetched_at = now_utc()
    payload: Any = fetch_json(feed_endpoint)
    entries: Any = payload.get("jobs", []) if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        entries = []
    postings = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        job = entry.get("attributes") or entry
        if not isinstance(job, dict):
            continue
        description_html = as_text(job.get("body") or job.get("description"))
        postings.append(
            JobPosting(
                employer_name=employer_name,
                title=as_text(job.get("title")),
                source_url=as_text(job.get("url") or job.get("application_url")),
                external_id=as_text(entry.get("id") or job.get("id")),
                description=description_html,
                description_format="html",
                fetched_at=fetched_at,
                location=_location(job),
                department=optional_text(
                    job.get("department") or job.get("team")
                ),
                published_at=parse_iso(
                    job.get("published-at")
                    or job.get("published_at")
                    or job.get("created-at")
                ),
            )
        )
    return FeedResponse(
        postings=postings, fetched_at=fetched_at, feed_endpoint=feed_endpoint
    )
