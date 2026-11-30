"""Model registry: importing this package registers all models on Base metadata."""

from app.models.ai import AiCache, AiUsageLog  # noqa: F401
from app.models.analysis import JobAnalysis  # noqa: F401
from app.models.application import (  # noqa: F401
    Application,
    ApplicationEvent,
    Submission,
    SubmissionAuthorization,
)
from app.models.cv_document import CvDocument  # noqa: F401
from app.models.cv_upload import UploadedCvDocument  # noqa: F401
from app.models.employer import Employer  # noqa: F401
from app.models.job import Job  # noqa: F401
from app.models.matching import JobMatch  # noqa: F401
from app.models.outreach import CoverLetter, SuggestedAnswer  # noqa: F401
from app.models.preferences import JobPreferences  # noqa: F401
from app.models.profile import (  # noqa: F401
    Achievement,
    Certification,
    Education,
    Experience,
    Profile,
    Project,
    Skill,
)
from app.models.saved_job import SavedJob  # noqa: F401
from app.models.security import RateLimitCounter, SecurityEvent  # noqa: F401
from app.models.sponsorship import SponsorshipClass, SponsorshipClassification  # noqa: F401
from app.models.task import TaskExecution  # noqa: F401
from app.models.user import User  # noqa: F401
from app.models.workflow import (  # noqa: F401
    SchedulerHeartbeat,
    SchedulerLease,
    WorkflowDefinition,
    WorkflowExecution,
)
