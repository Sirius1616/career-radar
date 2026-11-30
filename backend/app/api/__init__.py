"""API routers."""

from fastapi import APIRouter

from app.api import (
    activity,
    analysis,
    applications,
    auth,
    cv,
    discovery,
    employers,
    form_population,
    matching,
    outreach,
    preferences,
    profile,
    saved_jobs,
    sponsorship,
    submissions,
    workflows,
)

api_router = APIRouter()
api_router.include_router(activity.router)
api_router.include_router(analysis.router)
api_router.include_router(applications.router)
api_router.include_router(auth.router)
api_router.include_router(cv.router)
api_router.include_router(discovery.router)
api_router.include_router(employers.router)
api_router.include_router(form_population.router)
api_router.include_router(matching.router)
api_router.include_router(outreach.router)
api_router.include_router(profile.router)
api_router.include_router(preferences.router)
api_router.include_router(saved_jobs.router)
api_router.include_router(sponsorship.router)
api_router.include_router(submissions.router)
api_router.include_router(workflows.router)
