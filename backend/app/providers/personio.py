"""Personio public XML job feed client (jobs.personio.de|com)."""

from defusedxml import ElementTree as ET

from app.providers.jobs import (
    FeedError,
    FeedResponse,
    JobPosting,
    as_text,
    fetch_text,
    now_utc,
    optional_text,
    parse_iso,
)


def _node_text(node: ET.Element, path: str) -> str:
    found = node.find(path)
    return as_text(found.text) if found is not None else ""


def _description(node: ET.Element) -> tuple[str, str]:
    descriptions = node.findall(".//job_description")
    selected: ET.Element | None = None
    for item in descriptions:
        language = _node_text(item, "language").lower()
        if language in ("", "en", "en-us", "en-gb"):
            selected = item
            break
    if selected is None and descriptions:
        selected = descriptions[0]
    if selected is None:
        return "", "text"
    value = _node_text(selected, "description")
    return value, "html" if "<" in value and ">" in value else "text"


def fetch_personio(feed_endpoint: str, employer_name: str) -> FeedResponse:
    fetched_at = now_utc()
    raw = fetch_text(feed_endpoint)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise FeedError(f"Feed returned invalid XML: {feed_endpoint}") from exc
    nodes = [root] if root.tag == "job" else root.findall(".//job")
    postings = []
    for node in nodes:
        description, description_format = _description(node)
        postings.append(
            JobPosting(
                employer_name=employer_name,
                title=_node_text(node, "name"),
                source_url=as_text(
                    _node_text(node, "job_url")
                    or _node_text(node, "url")
                    or _node_text(node, "application_link")
                ),
                external_id=_node_text(node, "id"),
                description=description,
                description_format=description_format,
                fetched_at=fetched_at,
                location=optional_text(_node_text(node, "location")),
                department=optional_text(
                    _node_text(node, "recruiting_category")
                    or _node_text(node, "department")
                ),
                published_at=parse_iso(
                    _node_text(node, "created_at") or _node_text(node, "published_at")
                ),
            )
        )
    return FeedResponse(
        postings=postings, fetched_at=fetched_at, feed_endpoint=feed_endpoint
    )
