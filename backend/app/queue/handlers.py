"""Task handlers that bridge durable jobs to existing services."""

import uuid
from typing import Any

from app.db import session_scope
from app.models.job import Job
from app.queue import enqueue_task, register_handler
from app.services.analysis import run_job_analysis
from app.services.discovery import run_discovery
from app.services.matching import recompute_matches_for_user


@register_handler("discovery.run")
def run_discovery_task(payload: dict[str, Any]) -> dict[str, Any]:
    user_id = uuid.UUID(str(payload["user_id"]))
    with session_scope() as session:
        report = run_discovery(session, user_id)
        job_ids = [str(item) for item in report.job_ids]
    for job_id in job_ids:
        enqueue_task(
            "analysis.run",
            {"job_id": job_id},
            idempotency_key=f"analysis:{job_id}",
        )
    result = report.to_dict()
    result["job_ids"] = job_ids
    return result


@register_handler("analysis.run")
def run_analysis_task(payload: dict[str, Any]) -> dict[str, Any]:
    job_id = uuid.UUID(str(payload["job_id"]))
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise ValueError("Job not found")
        run_job_analysis(session, job)
        user_id = str(job.created_by)
    enqueue_task(
        "matching.recompute",
        {"user_id": user_id},
        idempotency_key=f"matching:{user_id}:{job_id}",
    )
    return {"job_id": str(job_id), "user_id": user_id}


@register_handler("matching.recompute")
def run_matching_task(payload: dict[str, Any]) -> dict[str, Any]:
    user_id = uuid.UUID(str(payload["user_id"]))
    with session_scope() as session:
        count = recompute_matches_for_user(session, user_id)
    return {"user_id": str(user_id), "jobs_scored": count}
