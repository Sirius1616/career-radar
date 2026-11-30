"""Supervised ATS form population from confirmed answers only."""

import json
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.application import Application
from app.models.outreach import SuggestedAnswer
from app.services.outreach import _is_sensitive

MANUAL_PLATFORMS = ("workday", "successfactors", "taleo", "icims")
CAPTCHA_MARKERS = ("recaptcha", "hcaptcha", "turnstile", "captcha")


@dataclass
class FormDraft:
    platform: str
    status: str
    source_url: str
    submission_blocked: bool
    fields: list[dict[str, Any]] = field(default_factory=list)


class _FormParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.fields: list[dict[str, Any]] = []
        self._label = ""
        self._in_label = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {key: value or "" for key, value in attrs}
        if tag == "label":
            self._label = ""
            self._in_label = True
        if tag in {"input", "textarea", "select"} and attributes.get("name"):
            self.fields.append(
                {
                    "name": attributes["name"],
                    "label": attributes.get("aria-label") or self._label,
                    "type": tag if tag != "input" else attributes.get("type", "text"),
                    "required": "required" in attributes,
                }
            )
            self._label = ""

    def handle_endtag(self, tag: str) -> None:
        if tag == "label":
            self._in_label = False

    def handle_data(self, data: str) -> None:
        if self._in_label and data.strip():
            self._label = (self._label + " " + data.strip()).strip()


def detect_platform(url: str) -> str:
    host = (urlparse(url).hostname or "").casefold()
    if any(marker in host for marker in MANUAL_PLATFORMS):
        return "manual_only"
    if host == "greenhouse.io" or host.endswith(".greenhouse.io"):
        return "greenhouse"
    if host == "lever.co" or host.endswith(".lever.co"):
        return "lever"
    return "manual_only"


def parse_form(html: str) -> list[dict[str, Any]]:
    parser = _FormParser()
    parser.feed(html)
    return parser.fields


def _normalise(value: str) -> str:
    return value.strip().casefold()


def _match_key(value: str) -> str:
    return " ".join(_normalise(value).replace("?", " ").split())


def _answers(session: Session, application: Application) -> dict[str, SuggestedAnswer]:
    answers = session.scalars(
        select(SuggestedAnswer).where(
            SuggestedAnswer.user_id == application.user_id,
            SuggestedAnswer.job_id == application.job_id,
        )
    ).all()
    return {_match_key(answer.question): answer for answer in answers}


def populate_form(
    session: Session, application: Application, *, html: str, source_url: str
) -> FormDraft:
    platform = detect_platform(source_url)
    if platform == "manual_only" or any(marker in html.casefold() for marker in CAPTCHA_MARKERS):
        return FormDraft(
            platform="manual_only",
            status="manual_only",
            source_url=source_url,
            submission_blocked=True,
        )

    supplied = {
        _normalise(key): value for key, value in json.loads(application.answers).items()
    }
    confirmed = _answers(session, application)
    fields: list[dict[str, Any]] = []
    for form_field in parse_form(html):
        name = _normalise(form_field["name"])
        label = _match_key(form_field["label"])
        matched = next(
            (
                answer
                for key, answer in confirmed.items()
                if key == name or (label and (key in label or label in key))
            ),
            None,
        )
        sensitive = _is_sensitive(form_field["label"] or form_field["name"])
        value = None
        if matched is not None and matched.confirmed:
            value = supplied.get(_normalise(matched.question), supplied.get(name))
        provenance: dict[str, Any] = {"source": "unfilled"}
        status = "unfilled"
        if matched is not None and (sensitive or matched.sensitive) and not matched.confirmed:
            status = "blocked"
            provenance = {"source": "suggested_answer", "requires_confirmation": True}
            value = None
        elif matched is not None and matched.confirmed and value is not None:
            status = "filled"
            provenance = {
                "source": "confirmed_answer",
                "answer_id": str(matched.id),
                "question": matched.question,
            }
        fields.append(
            {
                **form_field,
                "value": value,
                "status": status,
                "provenance": provenance,
            }
        )
    blocked = any(item["status"] == "blocked" for item in fields)
    incomplete = any(
        item["required"] and item["status"] != "filled" for item in fields
    )
    return FormDraft(
        platform=platform,
        status="review_ready" if not blocked and not incomplete else "blocked",
        source_url=source_url,
        submission_blocked=blocked or incomplete,
        fields=fields,
    )


def can_submit_draft(draft: FormDraft) -> bool:
    return draft.status == "review_ready" and not draft.submission_blocked
