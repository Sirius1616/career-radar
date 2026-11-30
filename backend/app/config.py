"""Application configuration loaded from environment variables."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "career-radar"
    environment: str = "development"
    log_level: str = "INFO"
    database_url: str | None = None
    anthropic_api_key: str | None = None
    auth_jwt_secret: str | None = None
    ai_cheap_model: str = "claude-3-5-haiku-latest"
    ai_capable_model: str = "claude-sonnet-4-5"
    ai_daily_budget_micro: int | None = None  # micro-USD (1e-6)
    ai_monthly_budget_micro: int | None = None
    scheduler_poll_seconds: int = 10
    scheduler_lease_ttl_seconds: int = 90
    scheduler_admin_emails: str = ""
    scheduler_submission_transport: str | None = None
    max_request_body_bytes: int = 1_000_000
    cv_upload_dir: str = "/var/lib/career-radar/cv-uploads"
    max_cv_upload_bytes: int = 5_000_000
    rate_limit_enabled: bool = True
    rate_limit_window_seconds: int = 60
    rate_limit_global_per_minute: int = 600
    rate_limit_write_per_minute: int = 120
    rate_limit_auth_per_minute: int = 10
    rate_limit_submission_per_minute: int = 20
    rate_limit_trigger_per_minute: int = 20


@lru_cache
def get_settings() -> Settings:
    return Settings()
