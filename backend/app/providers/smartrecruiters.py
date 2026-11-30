"""SmartRecruiters public postings API client."""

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


def fetch_smartrecruiters(feed_endpoint: str, employer_name: str) -> FeedResponse:
    fetched_at = now_utc()
    payload: dict[str, Any] = fetch_json(feed_endpoint)
    jobs = payload.get("postings") or payload.get("content") or []
    postings = []
    for job in jobs:
        description_html = as_text(job.get("descriptionHtml"))
        description_plain = as_text(job.get("descriptionPlain"))
        description = description_html or description_plain
        postings.append(
            JobPosting(
                employer_name=employer_name,
                title=as_text(job.get("name") or job.get("title")),
                source_url=as_text(job.get("publicUrl") or job.get("url")),
                external_id=as_text(job.get("id")),
                description=description,
                description_format="html" if description_html else "text",
                fetched_at=fetched_at,
                location=_location(job),
                department=optional_text(
                    nested_value(job, "department", "label") or job.get("department")
                ),
                published_at=parse_iso(job.get("createdAt") or job.get("publishedAt")),
            )
        )
    return FeedResponse(
        postings=postings, fetched_at=fetched_at, feed_endpoint=feed_endpoint
    )
