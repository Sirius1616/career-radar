"""Ashby public posting feed client (api.ashbyhq.com)."""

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


def fetch_ashby(feed_endpoint: str, employer_name: str) -> FeedResponse:
    fetched_at = now_utc()
    payload: dict[str, Any] = fetch_json(feed_endpoint)
    postings = []
    for job in payload.get("jobs", []):
        description_html = as_text(job.get("descriptionHtml"))
        description_plain = as_text(job.get("descriptionPlain"))
        description = description_html or description_plain
        postings.append(
            JobPosting(
                employer_name=employer_name,
                title=as_text(job.get("title")),
                source_url=as_text(
                    job.get("jobUrl") or job.get("applyUrl") or job.get("url")
                ),
                external_id=as_text(job.get("id")),
                description=description,
                description_format="html" if description_html else "text",
                fetched_at=fetched_at,
                location=optional_text(job.get("location")),
                department=optional_text(job.get("department") or job.get("team")),
                published_at=parse_iso(job.get("publishedAt") or job.get("published_at")),
            )
        )
    return FeedResponse(
        postings=postings, fetched_at=fetched_at, feed_endpoint=feed_endpoint
    )
