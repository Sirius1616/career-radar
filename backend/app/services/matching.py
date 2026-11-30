"""Deterministic matching engine: weighted breakdown plus always-visible disqualifiers."""

import hashlib
import json
import re
import uuid
from collections.abc import Iterable
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.analysis import JobAnalysis
from app.models.job import Job
from app.models.matching import JobMatch
from app.models.preferences import JobPreferences
from app.models.profile import Education, Experience, Profile, Project, Skill
from app.models.sponsorship import SponsorshipClass, SponsorshipClassification
from app.queue import enqueue_task

WEIGHTS = {
    "skills": 24,
    "experience": 14,
    "title_relevance": 14,
    "projects": 8,
    "education": 8,
    "seniority": 5,
    "location": 10,
    "work_arrangement": 5,
    "sponsorship": 7,
    "preferences": 5,
}
DISQUALIFIED_PROMINENCE_CAP = 20
AI_ESCALATION_NOTE = (
    "Low lexical overlap: fuzzy title/skill synonym escalation is available, "
    "but the core path stayed deterministic and did not call AI."
)
_TOKEN = re.compile(r"[a-z0-9+#]+")
_SALARY_NUMBER = re.compile(r"[£$€]?\s*([\d,]+(?:\.\d+)?)\s*(k)?", re.IGNORECASE)
_SENIORITY = ("junior", "mid", "senior", "lead", "principal", "staff")
_DEGREE_WORDS = ("bachelor", "master", "phd", "doctorate", "degree")


def _tokens(text: str | None) -> set[str]:
    return {
        token
        for token in _TOKEN.findall((text or "").lower())
        if len(token) > 1 and token not in {"and", "the", "for", "with", "from"}
    }


def _token_union(values: Iterable[str | None]) -> set[str]:
    result: set[str] = set()
    for value in values:
        result.update(_tokens(value))
    return result


def _coverage(required: set[str], available: set[str], neutral: float = 0.6) -> float:
    if not required:
        return neutral
    return len(required & available) / len(required)


def _split(value: str | None) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def _json_list(raw: str, key: str) -> list[str]:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, dict):
        return []
    values = parsed.get(key, [])
    return [str(value) for value in values] if isinstance(values, list) else []


def _analysis_payload(analysis: JobAnalysis | None) -> dict[str, Any]:
    if analysis is None:
        return {}
    try:
        parsed = json.loads(analysis.structured_analysis)
    except json.JSONDecodeError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    payload = parsed.get("analysis")
    return payload if isinstance(payload, dict) else {}


def _experience_years(experiences: list[Experience]) -> float:
    days = 0
    today = date.today()
    for experience in experiences:
        end = experience.end_date or today
        if end > experience.start_date:
            days += (end - experience.start_date).days
    return days / 365.25


def _annual_salary(job: Job, analysis: JobAnalysis | None) -> int | None:
    text = ""
    if analysis is not None:
        try:
            verified = json.loads(analysis.verified_fields)
        except json.JSONDecodeError:
            verified = {}
        salary = verified.get("salary_text") if isinstance(verified, dict) else None
        if isinstance(salary, dict) and isinstance(salary.get("value"), str):
            text = salary["value"]
    if not text:
        match = _SALARY_NUMBER.search(job.description)
        text = match.group(0) if match else ""
    match = _SALARY_NUMBER.search(text)
    if match is None:
        return None
    try:
        amount = float(match.group(1).replace(",", ""))
    except ValueError:
        return None
    if match.group(2):
        amount *= 1000
    lowered = text.lower()
    if "month" in lowered:
        amount *= 12
    elif "day" in lowered:
        amount *= 260
    elif "hour" in lowered:
        amount *= 2080
    return int(amount)


def _sponsorship_class(
    record: SponsorshipClassification | None,
) -> SponsorshipClass | None:
    if record is None or record.classification_failed:
        return None
    try:
        return SponsorshipClass(record.classification)
    except ValueError:
        return None


def _source_hash(
    job: Job,
    profile: Profile | None,
    skills: list[Skill],
    experiences: list[Experience],
    projects: list[Project],
    education: list[Education],
    preferences: JobPreferences | None,
    analysis: JobAnalysis | None,
    sponsorship: SponsorshipClassification | None,
) -> str:
    parts = [job.title, job.location or "", job.description]
    parts.extend(skill.name for skill in skills)
    parts.extend(f"{item.title}:{item.start_date}:{item.end_date}" for item in experiences)
    parts.extend(f"{item.name}:{item.description or ''}" for item in projects)
    parts.extend(f"{item.qualification}" for item in education)
    if preferences is not None:
        parts.extend(
            [
                preferences.job_titles or "",
                preferences.required_skills or "",
                str(preferences.min_experience_years),
                str(preferences.min_salary),
                str(preferences.remote_ok),
                str(preferences.hybrid_ok),
                str(preferences.onsite_ok),
                str(preferences.visa_sponsorship),
            ]
        )
    if analysis is not None:
        parts.extend([analysis.verified_fields, analysis.structured_analysis])
    if sponsorship is not None:
        parts.append(sponsorship.classification)
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def _build_breakdown(
    job: Job,
    profile: Profile | None,
    skills: list[Skill],
    experiences: list[Experience],
    projects: list[Project],
    education: list[Education],
    preferences: JobPreferences | None,
    analysis: JobAnalysis | None,
    sponsorship: SponsorshipClass | None,
) -> tuple[dict[str, dict[str, Any]], bool]:
    payload = _analysis_payload(analysis)
    mandatory = payload.get("mandatory_skills") or []
    optional = payload.get("optional_skills") or []
    qualifications = payload.get("qualifications") or []
    if not isinstance(mandatory, list):
        mandatory = []
    if not isinstance(optional, list):
        optional = []
    if not isinstance(qualifications, list):
        qualifications = []

    profile_skill_tokens = _token_union(skill.name for skill in skills)
    mandatory_tokens = _token_union(str(item) for item in mandatory)
    optional_tokens = _token_union(str(item) for item in optional)
    job_title_tokens = _tokens(job.title)
    experience_titles = [item.title for item in experiences]
    project_text = _token_union(
        [item.name for item in projects] + [item.description or "" for item in projects]
    )
    education_tokens = _token_union(item.qualification for item in education)
    years = _experience_years(experiences)
    min_years = preferences.min_experience_years if preferences else None
    salary = _annual_salary(job, analysis)
    description = (job.description or "").lower()
    now = datetime.now(UTC)

    skill_mandatory_coverage = _coverage(mandatory_tokens, profile_skill_tokens, 0.5)
    skill_optional_coverage = _coverage(optional_tokens, profile_skill_tokens, 0.5)
    skills_ratio = (
        0.7 * skill_mandatory_coverage + 0.3 * skill_optional_coverage
        if mandatory_tokens or optional_tokens
        else 0.6
    )
    experience_ratio = (
        min(1.0, years / min_years) if min_years and min_years > 0 else 0.6
    )
    desired_titles = _split(preferences.job_titles if preferences else None) + experience_titles
    title_ratio = (
        max(
            _coverage(_tokens(title), job_title_tokens, 0.5)
            for title in desired_titles
        )
        if desired_titles
        else 0.6
    )
    job_requirement_tokens = job_title_tokens | mandatory_tokens
    projects_ratio = (
        _coverage(job_requirement_tokens, project_text, 0.4)
        if project_text and job_requirement_tokens
        else 0.0
    )
    qualification_text = " ".join(str(item) for item in qualifications).lower()
    has_degree = any(word in qualification_text for word in _DEGREE_WORDS)
    education_ratio = 0.6 if education_tokens else 0.3
    if has_degree:
        education_ratio = 1.0 if education_tokens else 0.3

    job_seniority = {word for word in _SENIORITY if word in job.title.lower()}
    profile_seniority = _token_union(experience_titles) & set(_SENIORITY)
    seniority_ratio = (
        1.0 if job_seniority and job_seniority & profile_seniority else 0.3
        if job_seniority
        else 0.6
    )

    location_tokens = _tokens(job.location)
    wanted_locations = _token_union(
        [
            preferences.countries if preferences else None,
            preferences.cities if preferences else None,
        ]
    )
    if wanted_locations:
        location_ratio = 1.0 if wanted_locations & location_tokens else 0.0
    elif "remote" in description and preferences and preferences.remote_ok:
        location_ratio = 1.0
    elif preferences and preferences.relocation_ok:
        location_ratio = 0.7
    else:
        location_ratio = 0.4

    arrangement = (
        "remote" if "remote" in description else "hybrid" if "hybrid" in description else "onsite"
    )
    allowed = bool(
        preferences
        and (
            (arrangement == "remote" and preferences.remote_ok)
            or (arrangement == "hybrid" and preferences.hybrid_ok)
            or (arrangement == "onsite" and preferences.onsite_ok)
        )
    )
    arrangement_ratio = 1.0 if allowed else 0.6 if arrangement == "onsite" else 0.0

    wants_sponsorship = bool(preferences and preferences.visa_sponsorship == "required")
    if not wants_sponsorship:
        sponsorship_ratio = 0.8
    elif sponsorship is SponsorshipClass.EXPLICITLY_AVAILABLE:
        sponsorship_ratio = 1.0
    elif sponsorship is SponsorshipClass.POTENTIALLY_AVAILABLE:
        sponsorship_ratio = 0.7
    else:
        sponsorship_ratio = 0.0

    preference_checks: list[bool] = []
    if preferences and preferences.min_salary and salary is not None:
        preference_checks.append(salary >= preferences.min_salary)
    if preferences and preferences.employment_type:
        normalised_description = re.sub(r"[-_]+", " ", description)
        preference_checks.append(
            preferences.employment_type.replace("_", " ") in normalised_description
        )
    if preferences and preferences.max_posting_age_days and job.published_at:
        published = job.published_at
        if published.tzinfo is None:
            published = published.replace(tzinfo=UTC)
        preference_checks.append((now - published).days <= preferences.max_posting_age_days)
    preference_ratio = (
        sum(preference_checks) / len(preference_checks) if preference_checks else 0.6
    )

    ratios = {
        "skills": skills_ratio,
        "experience": experience_ratio,
        "title_relevance": title_ratio,
        "projects": projects_ratio,
        "education": education_ratio,
        "seniority": seniority_ratio,
        "location": location_ratio,
        "work_arrangement": arrangement_ratio,
        "sponsorship": sponsorship_ratio,
        "preferences": preference_ratio,
    }
    evidence = {
        "skills": (
            f"mandatory {len(mandatory_tokens & profile_skill_tokens)}/"
            f"{len(mandatory_tokens)}"
        ),
        "experience": f"{years:.1f} years of experience",
        "title_relevance": "best overlap with preferred/experience titles",
        "projects": f"job requirements matched against {len(projects)} projects",
        "education": "qualification keywords matched against profile education",
        "seniority": "seniority level matched against experience titles",
        "location": job.location or "no location stated",
        "work_arrangement": arrangement,
        "sponsorship": sponsorship.value if sponsorship else "no classification",
        "preferences": f"{sum(preference_checks)}/{len(preference_checks)} explicit preferences",
    }
    breakdown = {
        name: {
            "score": round(WEIGHTS[name] * ratio),
            "max": WEIGHTS[name],
            "evidence": evidence[name],
        }
        for name, ratio in ratios.items()
    }
    low_overlap = title_ratio < 0.4 or skills_ratio < 0.4
    return breakdown, low_overlap


def _disqualifiers(
    job: Job,
    preferences: JobPreferences | None,
    skills: list[Skill],
    analysis: JobAnalysis | None,
    sponsorship: SponsorshipClass | None,
) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    profile_skills = _token_union(skill.name for skill in skills)
    for skill in _split(preferences.required_skills if preferences else None):
        if not _tokens(skill) & profile_skills:
            found.append(
                {
                    "code": "required_skill_missing",
                    "reason": f"Profile does not evidence required skill: {skill}",
                    "source": "preferences.required_skills",
                }
            )
    for skill in _analysis_payload(analysis).get("mandatory_skills") or []:
        name = str(skill)
        if not _tokens(name) & profile_skills:
            found.append(
                {
                    "code": "mandatory_skill_missing",
                    "reason": f"Posting mandatory skill not evidenced: {name}",
                    "source": "analysis.mandatory_skills",
                }
            )
    if preferences and preferences.visa_sponsorship == "required":
        if sponsorship is SponsorshipClass.EXPLICITLY_UNAVAILABLE:
            found.append(
                {
                    "code": "sponsorship_unavailable",
                    "reason": "Employer explicitly states sponsorship is unavailable",
                    "source": "sponsorship.classification",
                }
            )
        elif sponsorship not in (
            SponsorshipClass.EXPLICITLY_AVAILABLE,
            SponsorshipClass.POTENTIALLY_AVAILABLE,
        ):
            found.append(
                {
                    "code": "sponsorship_not_confirmed",
                    "reason": "Sponsorship is required but not confirmed for this posting",
                    "source": "sponsorship.classification",
                }
            )
    return found[:20]


def get_match(session: Session, job_id: uuid.UUID) -> JobMatch | None:
    return session.scalar(select(JobMatch).where(JobMatch.job_id == job_id))


def score_job(session: Session, job: Job, force: bool = False) -> JobMatch:
    profile = session.scalar(select(Profile).where(Profile.user_id == job.created_by))
    skills = (
        list(session.scalars(select(Skill).where(Skill.profile_id == profile.id)).all())
        if profile
        else []
    )
    experiences = (
        list(session.scalars(select(Experience).where(Experience.profile_id == profile.id)).all())
        if profile
        else []
    )
    projects = (
        list(session.scalars(select(Project).where(Project.profile_id == profile.id)).all())
        if profile
        else []
    )
    education = (
        list(session.scalars(select(Education).where(Education.profile_id == profile.id)).all())
        if profile
        else []
    )
    preferences = session.scalar(
        select(JobPreferences).where(JobPreferences.user_id == job.created_by)
    )
    analysis = session.scalar(select(JobAnalysis).where(JobAnalysis.job_id == job.id))
    sponsorship_record = session.scalar(
        select(SponsorshipClassification).where(SponsorshipClassification.job_id == job.id)
    )
    sponsorship = _sponsorship_class(sponsorship_record)
    source_hash = _source_hash(
        job,
        profile,
        skills,
        experiences,
        projects,
        education,
        preferences,
        analysis,
        sponsorship_record,
    )
    existing = get_match(session, job.id)
    if existing is not None and not force and existing.source_hash == source_hash:
        return existing

    breakdown, escalation = _build_breakdown(
        job,
        profile,
        skills,
        experiences,
        projects,
        education,
        preferences,
        analysis,
        sponsorship,
    )
    disqualifiers = _disqualifiers(job, preferences, skills, analysis, sponsorship)
    score = sum(entry["score"] for entry in breakdown.values())
    cap = DISQUALIFIED_PROMINENCE_CAP if disqualifiers else 100
    match = existing or JobMatch(job_id=job.id, created_by=job.created_by)
    match.score = score
    match.display_score = min(score, cap)
    match.prominence_cap = cap
    match.breakdown = json.dumps(breakdown)
    match.disqualifiers = json.dumps(disqualifiers)
    match.has_disqualifier = bool(disqualifiers)
    match.ai_escalation_available = escalation
    match.source_hash = source_hash
    match.scored_at = datetime.now(UTC)
    session.add(match)
    session.flush()
    return match


def recompute_matches_for_user(
    session: Session, user_id: uuid.UUID, force: bool = True
) -> int:
    """Refresh all matches for a user.

    Profile/preference writes call this inline; the worker queue introduced in
    #56 can call the same function for large sets without changing scoring logic.
    """
    jobs = list(session.scalars(select(Job).where(Job.created_by == user_id)).all())
    for job in jobs:
        score_job(session, job, force=force)
    return len(jobs)


def enqueue_matching(user_id: uuid.UUID) -> int:
    return enqueue_task(
        "matching.recompute",
        {"user_id": str(user_id)},
        idempotency_key=f"matching:{user_id}",
    )
