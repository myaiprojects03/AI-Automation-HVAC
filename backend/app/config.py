from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_SECRET_KEY = "dev-only-secret-change-me-in-production-0000"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./dev.db"
    redis_url: str = "redis://localhost:6379"
    secret_key: str = DEFAULT_SECRET_KEY
    access_token_minutes: int = 60 * 12
    cors_origins: list[str] = ["http://localhost:5173"]
    company_name: str = "Summit Ridge Heating & Cooling"
    public_base_url: str = "http://localhost:5173"  # used for booking links in emails
    api_base_url: str = ""  # the API's own public address, when it differs from the dashboard's

    # Hosting. Vercel sets VERCEL itself.
    vercel: bool = False
    signup_enabled: bool | None = None  # unset: open on your own machine, closed when hosted
    rate_limits_enabled: bool | None = None  # unset: off on your own machine, on when hosted
    cron_secret: str = ""  # lets the scheduler call /api/cron/run; empty switches that endpoint off

    # Background jobs: "inline" runs jobs immediately in-process (dev, tests);
    # "arq" pushes them to Redis for the worker.
    queue_mode: str = "inline"
    # In inline mode the API process runs the timed jobs (escalations, reminders, follow-ups, CRM retries)
    # every 30 seconds. Tests switch this off so a background run can't interfere with a test.
    inline_periodic: bool = True

    # Email: "outbox" records the message and marks it sent (no network).
    # "smtp" delivers through any SMTP server, e.g. the Mailtrap sandbox inbox.
    email_provider: str = "outbox"
    from_email: str = "hello@summitridge.example"
    from_name: str = "Summit Ridge Heating & Cooling"
    smtp_host: str = "sandbox.smtp.mailtrap.io"
    smtp_port: int = 2525
    smtp_user: str = ""
    smtp_password: str = ""

    # Qualification: with no key we use the rule-based qualifier only.
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.1-flash-lite"
    llm_timeout_seconds: float = 15.0

    # Emergency handling
    escalation_minutes: int = 5

    # Booking: slots are generated from these business hours, in the company's time zone.
    timezone: str = "America/Denver"
    business_open_hour: int = 8
    business_close_hour: int = 17  # the last slot ends at this hour
    business_days: list[int] = [0, 1, 2, 3, 4, 5]  # Monday=0 ... Sunday=6
    booking_slot_minutes: int = 60
    booking_days_ahead: int = 14
    booking_min_notice_hours: int = 2
    booking_capacity: int = 2  # appointments that can overlap (technicians available)

    # Follow-ups (Phase 5). Marketing emails: nurture, estimate follow-ups, seasonal campaign, review request.
    followups_enabled: bool = True
    nurture_delays_hours: list[int] = [24, 72, 168]  # silent lead: 1st, 2nd, 3rd nudge, counted from the inquiry
    estimate_followup_delays_days: list[int] = [3, 7, 14]  # counted from when the estimate was sent
    review_request_delay_hours: int = 24  # after "job completed"
    followup_grace_hours: int = 48  # a step that is this late is skipped, not sent (no bursts after downtime or on old data)
    google_review_url: str = "https://g.page/r/summit-ridge-demo/review"  # fictional placeholder
    # Send-rate limits for marketing email (service emails such as confirmations are never limited).
    marketing_max_per_hour: int = 20
    marketing_max_per_day: int = 25  # also keeps a free Mailtrap sandbox (about 100 emails a month) from filling up
    marketing_min_gap_hours: int = 20  # at most one marketing email per customer in this window

    # CRM: "auto" uses HubSpot when a token is set, otherwise no CRM. "mock" keeps everything in memory.
    crm_provider: str = "auto"  # auto | none | mock | hubspot
    hubspot_private_app_token: str = ""
    hubspot_portal_id: str = ""  # optional: only used to build "open in HubSpot" links
    hubspot_pipeline_label: str = "HVAC Leads"
    crm_max_attempts: int = 5

    # Calendar: "auto" uses Google when the two settings below are filled in and the file exists, else a no-op.
    calendar_provider: str = "auto"  # auto | none | google
    google_service_account_file: str = ""
    google_service_account_json: str = ""  # the key file's contents, for hosts without a file system for secrets
    google_calendar_id: str = ""

    @field_validator("database_url")
    @classmethod
    def _use_psycopg(cls, url: str) -> str:
        """Hosting providers hand out postgres:// addresses; point them at the driver we install."""
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix):]
        return url

    @model_validator(mode="after")
    def _apply_hosting_rules(self):
        if self.signup_enabled is None:
            self.signup_enabled = not self.vercel
        if self.rate_limits_enabled is None:
            self.rate_limits_enabled = self.vercel
        if not self.vercel:
            return self
        problems = []
        if self.secret_key == DEFAULT_SECRET_KEY or len(self.secret_key) < 32:
            problems.append("SECRET_KEY must be your own random value of 32 characters or more")
        if self.database_url.startswith("sqlite"):
            problems.append("DATABASE_URL must point at Postgres")
        if "localhost" in self.public_base_url:
            problems.append("PUBLIC_BASE_URL must be the dashboard's public address")
        if problems:
            raise ValueError("Not safe to run hosted: " + "; ".join(problems))
        self.inline_periodic = False  # no long-running process: a scheduler calls /api/cron/run instead
        return self


settings = Settings()
