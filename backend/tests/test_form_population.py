"""Supervised ATS form-population tests (issue #54)."""

import hashlib
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import session_scope
from app.main import create_app
from app.models.employer import Employer
from app.models.job import Job
from app.models.outreach import SuggestedAnswer
from app.models.user import User
from app.security import create_access_token, hash_password
from app.services.applications import create_application

PASSWORD = "correct-horse-battery"
FIXTURES = Path(__file__).parent / "fixtures"
GREENHOUSE_HTML = (FIXTURES / "greenhouse_form.html").read_text()
LEVER_HTML = (FIXTURES / "lever_form.html").read_text()
GREENHOUSE_URL = "https://boards.greenhouse.io/example/jobs/123"
LEVER_URL = "https://jobs.lever.co/example/123"
WORKDAY_URL = "https://example.myworkdayjobs.com/en-US/example/job/123"
SPOOFED_GREENHOUSE_URL = "https://greenhouse.example.com/jobs/123"


@pytest.fixture(scope="session")
def app(engine) -> Iterator[TestClient]:
    yield TestClient(create_app())


def _headers(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(uuid.UUID(user_id))}"}


def _seed(email: str, answers: dict[str, str]) -> tuple[str, str, str]:
    with session_scope() as session:
        user = User(email=email, password_hash=hash_password(PASSWORD))
        session.add(user)
        session.flush()
        employer = Employer(
            created_by=user.id,
            name="Example",
            career_url=f"https://example.com/{email}",
            normalized_url=f"https://example.com/{email}",
            ats_provider=None,
        )
        session.add(employer)
        session.flush()
        job = Job(
            employer_id=employer.id,
            created_by=user.id,
            title="Backend Engineer",
            source_url=f"https://example.com/{email}/job",
            dedupe_key=f"form-{email}",
            published_at=datetime.now(UTC) - timedelta(days=1),
            first_seen_at=datetime.now(UTC),
            last_seen_at=datetime.now(UTC),
            status="analysed",
            location="London, UK",
            description="Python role",
            description_format="text",
            feed_metadata="{}",
        )
        session.add(job)
        session.flush()
        application = create_application(session, job, answers=answers)
        session.flush()
        return str(user.id), str(job.id), str(application.id)


def _add_answer(
    user_id: str, job_id: str, question: str, *, sensitive: bool, confirmed: bool
) -> str:
    with session_scope() as session:
        answer = SuggestedAnswer(
            user_id=uuid.UUID(user_id),
            job_id=uuid.UUID(job_id),
            question=question,
            question_hash=hashlib.sha256(question.strip().casefold().encode()).hexdigest(),
            answer="Verified answer",
            sensitive=sensitive,
            requires_confirmation=sensitive,
            confirmed=confirmed,
        )
        session.add(answer)
        session.flush()
        return str(answer.id)


def _field(body: dict, name: str) -> dict:
    return next(item for item in body["fields"] if item["name"] == name)


def test_greenhouse_draft_has_field_provenance_and_can_be_reviewed(app) -> None:
    user_id, job_id, application_id = _seed(
        "form-greenhouse@example.com",
        {"why": "Verified Python experience", "work_authorization": "Yes"},
    )
    why_id = _add_answer(
        user_id, job_id, "Why are you interested?", sensitive=False, confirmed=True
    )
    auth_id = _add_answer(
        user_id,
        job_id,
        "Are you legally authorised to work in the UK?",
        sensitive=True,
        confirmed=True,
    )

    response = app.post(
        f"/applications/{application_id}/form-draft",
        headers=_headers(user_id),
        json={"html": GREENHOUSE_HTML, "source_url": GREENHOUSE_URL},
    )
    body = response.json()

    assert response.status_code == 200, response.text
    assert body["platform"] == "greenhouse"
    assert body["status"] == "review_ready"
    assert body["can_submit"] is True
    assert _field(body, "why")["value"] == "Verified Python experience"
    assert _field(body, "why")["provenance"]["answer_id"] == why_id
    assert _field(body, "work_authorization")["value"] == "Yes"
    assert _field(body, "work_authorization")["provenance"]["answer_id"] == auth_id
    assert _field(body, "notes")["status"] == "unfilled"


def test_unconfirmed_sensitive_declaration_blocks_submission(app) -> None:
    user_id, job_id, application_id = _seed(
        "form-sensitive@example.com",
        {"why": "Verified Python experience", "work_authorization": "Yes"},
    )
    _add_answer(user_id, job_id, "Why are you interested?", sensitive=False, confirmed=True)
    _add_answer(
        user_id,
        job_id,
        "Are you legally authorised to work in the UK?",
        sensitive=True,
        confirmed=False,
    )

    body = app.post(
        f"/applications/{application_id}/form-draft",
        headers=_headers(user_id),
        json={"html": GREENHOUSE_HTML, "source_url": GREENHOUSE_URL},
    ).json()

    auth = _field(body, "work_authorization")
    assert auth["status"] == "blocked"
    assert auth["value"] is None
    assert auth["provenance"]["requires_confirmation"] is True
    assert body["submission_blocked"] is True
    assert body["can_submit"] is False


def test_unconfirmed_non_sensitive_answer_is_not_included(app) -> None:
    user_id, job_id, application_id = _seed(
        "form-unconfirmed@example.com",
        {"why": "Unconfirmed answer", "work_authorization": "Yes"},
    )
    _add_answer(user_id, job_id, "Why are you interested?", sensitive=False, confirmed=False)
    _add_answer(
        user_id,
        job_id,
        "Are you legally authorised to work in the UK?",
        sensitive=True,
        confirmed=True,
    )

    body = app.post(
        f"/applications/{application_id}/form-draft",
        headers=_headers(user_id),
        json={"html": GREENHOUSE_HTML, "source_url": GREENHOUSE_URL},
    ).json()

    why = _field(body, "why")
    assert why["status"] == "unfilled"
    assert why["value"] is None
    assert why["provenance"]["source"] == "unfilled"
    assert body["can_submit"] is False


def test_lever_salary_question_is_sensitive(app) -> None:
    user_id, job_id, application_id = _seed(
        "form-lever@example.com",
        {"why": "Verified Python experience", "salary_expectations": "£70,000"},
    )
    _add_answer(user_id, job_id, "Why are you interested?", sensitive=False, confirmed=True)
    _add_answer(
        user_id, job_id, "What are your salary expectations?", sensitive=True, confirmed=False
    )

    body = app.post(
        f"/applications/{application_id}/form-draft",
        headers=_headers(user_id),
        json={"html": LEVER_HTML, "source_url": LEVER_URL},
    ).json()

    assert body["platform"] == "lever"
    assert _field(body, "salary_expectations")["status"] == "blocked"
    assert body["can_submit"] is False


def test_prohibited_platform_is_manual_only_and_never_populated(app) -> None:
    user_id, _, application_id = _seed(
        "form-workday@example.com", {"why": "Verified Python experience"}
    )

    body = app.post(
        f"/applications/{application_id}/form-draft",
        headers=_headers(user_id),
        json={"html": GREENHOUSE_HTML, "source_url": WORKDAY_URL},
    ).json()

    assert body["platform"] == "manual_only"
    assert body["status"] == "manual_only"
    assert body["fields"] == []
    assert body["submission_blocked"] is True
    assert body["can_submit"] is False


def test_unknown_host_is_manual_only_even_when_name_contains_supported_ats(app) -> None:
    user_id, _, application_id = _seed(
        "form-spoofed@example.com", {"why": "Verified Python experience"}
    )

    body = app.post(
        f"/applications/{application_id}/form-draft",
        headers=_headers(user_id),
        json={"html": GREENHOUSE_HTML, "source_url": SPOOFED_GREENHOUSE_URL},
    ).json()

    assert body["platform"] == "manual_only"
    assert body["fields"] == []
    assert body["can_submit"] is False


def test_captcha_form_is_manual_only(app) -> None:
    user_id, _, application_id = _seed(
        "form-captcha@example.com", {"why": "Verified Python experience"}
    )
    html = GREENHOUSE_HTML.replace("</form>", '<div class="g-recaptcha"></div></form>')

    body = app.post(
        f"/applications/{application_id}/form-draft",
        headers=_headers(user_id),
        json={"html": html, "source_url": GREENHOUSE_URL},
    ).json()

    assert body["platform"] == "manual_only"
    assert body["fields"] == []
    assert body["can_submit"] is False


def test_form_draft_requires_ownership(app) -> None:
    _, _, application_id = _seed("form-owner@example.com", {})
    other_id, _, _ = _seed("form-other@example.com", {})

    response = app.post(
        f"/applications/{application_id}/form-draft",
        headers=_headers(other_id),
        json={"html": GREENHOUSE_HTML, "source_url": GREENHOUSE_URL},
    )
    assert response.status_code == 404
