"""Recruitee public offers feed client (recruitee.com)."""

from typing import Any

from app.providers.jobs import (
    FeedResponse,
    JobPosting,
    as_text,
    fetch_json,
    nested_value,
    now_utc,
    optional_text,
    parse_iso,
)


def _location(job: dict[str, Any]) -> str | None:
    parts = [
        as_text(nested_value(job, "location", "city")),
        as_text(nested_value(job, "location", "country")),
    ]
    return ", ".join(part for part in parts if part) or None


def fetch_recruitee(feed_endpoint: str, employer_name: str) -> FeedResponse:
    fetched_at = now_utc()
    payload: dict[str, Any] = fetch_json(feed_endpoint)
    postings = []
    for job in payload.get("offers", []):
        description_html = as_text(job.get("description") or job.get("description_html"))
        postings.append(
            JobPosting(
                employer_name=employer_name,
                title=as_text(job.get("title")),
                source_url=as_text(job.get("url") or job.get("careers_url")),
                external_id=as_text(job.get("id")),
                description=description_html,
                description_format="html",
                fetched_at=fetched_at,
                location=_location(job),
                department=optional_text(job.get("department") or job.get("category")),
                published_at=parse_iso(job.get("created_at") or job.get("published_at")),
            )
        )
    return FeedResponse(
        postings=postings, fetched_at=fetched_at, feed_endpoint=feed_endpoint
    )
