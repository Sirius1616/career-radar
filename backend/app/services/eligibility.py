"""Nigeria-based eligibility outlook from editable route data; deterministic, no AI."""

import hashlib
import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.analysis import JobAnalysis
from app.models.eligibility import EligibilityAssessment, EligibilityRoute
from app.models.job import Job
from app.models.sponsorship import SponsorshipClass, SponsorshipClassification

VERIFICATION_INTERVAL = timedelta(days=7)
CAVEAT = (
    "Informational only: general statements are never personal eligibility. "
    "Only the employer and immigration authorities can confirm an outcome."
)
_CURRENCIES = {"£": "GBP", "€": "EUR", "$": "USD"}
_PERIOD_MULTIPLIERS = {"year": 1, "annum": 1, "month": 12, "day": 260, "hour": 2080}
_SALARY = re.compile(
    r"([£$€])\s*([\d,]+(?:\.\d+)?)\s*(k)?"
    r"(?:\s*(?:per|/)\s*(year|annum|month|day|hour))?",
    re.IGNORECASE,
)


class Outlook(StrEnum):
    LIKELY = "likely"
    POSSIBLE = "possible"
    UNLIKELY = "unlikely"
    UNCERTAIN = "uncertain"


def _json_list(raw: str) -> list[str]:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return [str(item) for item in parsed] if isinstance(parsed, list) else []


def _verified_salary(job: Job, analysis: JobAnalysis | None) -> str | None:
    if analysis is not None:
        try:
            verified = json.loads(analysis.verified_fields)
        except json.JSONDecodeError:
            verified = {}
        salary = verified.get("salary_text") if isinstance(verified, dict) else None
        if isinstance(salary, dict) and isinstance(salary.get("value"), str):
            return salary["value"]
    match = _SALARY.search(job.description)
    return match.group(0) if match else None


def _annual_salary(job: Job, analysis: JobAnalysis | None) -> tuple[int | None, str | None]:
    text = _verified_salary(job, analysis)
    if not text:
        return None, "no salary was stated in the posting"
    match = _SALARY.search(text)
    if match is None:
        return None, f"salary text could not be parsed: {text}"
    currency = _CURRENCIES[match.group(1)]
    try:
        amount = float(match.group(2).replace(",", ""))
    except ValueError:
        return None, f"salary text could not be parsed: {text}"
    if match.group(3):
        amount *= 1000
    period = (match.group(4) or "year").lower()
    amount *= _PERIOD_MULTIPLIERS.get(period, 1)
    return int(amount), currency


def _location_matches(location: str, keyword: str) -> bool:
    if len(keyword) <= 3:
        return re.search(rf"\b{re.escape(keyword)}\b", location) is not None
    return keyword in location


def _select_route(location: str, routes: list[EligibilityRoute]) -> EligibilityRoute | None:
    lowered = location.lower()
    if not lowered:
        return None
    for route in routes:
        if any(
            _location_matches(lowered, keyword)
            for keyword in _json_list(route.location_keywords)
        ):
            return route
    return None


def _source_hash(
    job: Job,
    sponsorship: SponsorshipClassification | None,
    analysis: JobAnalysis | None,
    routes: list[EligibilityRoute],
) -> str:
    parts = [job.title, job.location or "", job.description]
    if sponsorship is not None:
        parts.extend([sponsorship.classification, sponsorship.verified_at.isoformat()])
    if analysis is not None:
        parts.extend([analysis.verified_fields, analysis.structured_analysis])
    parts.extend(
        f"{route.slug}:{route.salary_threshold_annual}:{route.updated_at.isoformat()}"
        for route in routes
    )
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def is_due(assessment: EligibilityAssessment, now: datetime | None = None) -> bool:
    moment = now or datetime.now(UTC)
    verification_at = assessment.next_verification_at
    if verification_at.tzinfo is None:
        verification_at = verification_at.replace(tzinfo=UTC)
    return verification_at <= moment


def get_assessment(session: Session, job_id: uuid.UUID) -> EligibilityAssessment | None:
    return session.scalar(
        select(EligibilityAssessment).where(EligibilityAssessment.job_id == job_id)
    )


def assess_eligibility(
    session: Session, job: Job, force: bool = False
) -> EligibilityAssessment:
    routes = list(
        session.scalars(
            select(EligibilityRoute).where(EligibilityRoute.active.is_(True)).order_by(
                EligibilityRoute.country
            )
        ).all()
    )
    sponsorship = session.scalar(
        select(SponsorshipClassification).where(SponsorshipClassification.job_id == job.id)
    )
    analysis = session.scalar(
        select(JobAnalysis).where(JobAnalysis.job_id == job.id)
    )
    source_hash = _source_hash(job, sponsorship, analysis, routes)
    existing = get_assessment(session, job.id)
    now = datetime.now(UTC)
    if (
        existing is not None
        and not force
        and existing.source_hash == source_hash
        and not is_due(existing, now)
    ):
        return existing

    stance = None
    if sponsorship is not None and not sponsorship.classification_failed:
        try:
            stance = SponsorshipClass(sponsorship.classification)
        except ValueError:
            stance = None
    route = _select_route(job.location or "", routes)

    cited: list[str] = []
    missing: list[str] = []
    reasons: list[str] = []
    if route is not None:
        cited.append(
            f"{route.country} {route.slug}: annual salary at least "
            f"{route.currency} {route.salary_threshold_annual:,}"
        )
        cited.extend(
            f"{route.country} {route.slug}: {item}"
            for item in _json_list(route.required_evidence)
        )

    if stance is SponsorshipClass.EXPLICITLY_UNAVAILABLE:
        outlook = Outlook.UNLIKELY
        reasons.append("employer explicitly states visa sponsorship is unavailable")
    elif stance is None or stance in (
        SponsorshipClass.NOT_MENTIONED,
        SponsorshipClass.UNCLEAR,
    ):
        outlook = Outlook.UNCERTAIN
        missing.append("an explicit employer sponsorship statement verified in the posting")
    elif route is None:
        outlook = Outlook.UNCERTAIN
        missing.append("a destination country matching an editable visa route")
    else:
        occupation_keywords = _json_list(route.occupation_keywords)
        if occupation_keywords and not any(
            keyword in job.title.lower() for keyword in occupation_keywords
        ):
            outlook = Outlook.UNLIKELY
            reasons.append("job title does not match the route's eligible occupation keywords")
        else:
            salary, currency_or_error = _annual_salary(job, analysis)
            if salary is None:
                outlook = Outlook.UNCERTAIN
                missing.append(
                    f"an annual salary in {route.currency} meeting the "
                    f"{route.currency} {route.salary_threshold_annual:,} threshold"
                )
                if currency_or_error:
                    reasons.append(currency_or_error)
            elif currency_or_error != route.currency:
                outlook = Outlook.UNCERTAIN
                missing.append(f"an annual salary stated in {route.currency}")
                reasons.append(
                    f"salary currency {currency_or_error} does not match "
                    f"route currency {route.currency}"
                )
            elif salary < route.salary_threshold_annual:
                outlook = Outlook.UNLIKELY
                reasons.append(
                    f"salary {route.currency} {salary:,} is below the route threshold "
                    f"of {route.currency} {route.salary_threshold_annual:,}"
                )
            else:
                outlook = (
                    Outlook.LIKELY
                    if stance is SponsorshipClass.EXPLICITLY_AVAILABLE
                    else Outlook.POSSIBLE
                )
                reasons.append("sponsorship stance and route requirements align")
                if stance is SponsorshipClass.POTENTIALLY_AVAILABLE:
                    missing.append("written confirmation that case-by-case sponsorship applies")

    next_verification = now + VERIFICATION_INTERVAL
    details: dict[str, Any] = {
        "outlook": outlook.value,
        "route": (
            {
                "slug": route.slug,
                "country": route.country,
                "requirements_url": route.requirements_url,
                "currency": route.currency,
                "salary_threshold_annual": route.salary_threshold_annual,
                "notes": route.notes,
            }
            if route is not None
            else None
        ),
        "cited_requirements": cited,
        "required_evidence": _json_list(route.required_evidence) if route else [],
        "considered_routes": [item.slug for item in routes],
        "reasons": reasons,
        "missing_evidence": missing,
        "uncertainty": {"caveat": CAVEAT, "missing_evidence": missing},
        "sponsorship": {
            "classification": stance.value if stance is not None else None,
            "source_url": job.source_url,
        },
        "next_verification": next_verification.isoformat(),
    }
    assessment = existing or EligibilityAssessment(
        job_id=job.id, created_by=job.created_by
    )
    assessment.route_slug = route.slug if route is not None else None
    assessment.outlook = outlook.value
    assessment.details = json.dumps(details)
    assessment.source_hash = source_hash
    assessment.assessed_at = now
    assessment.next_verification_at = next_verification
    session.add(assessment)
    session.flush()
    return assessment
