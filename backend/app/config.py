import os
from typing import Optional
from urllib.parse import urlsplit, urlunsplit
from pydantic import BaseModel, Field
from dotenv import load_dotenv

# Load environment variables from backend/.env if present
env_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".env"))
if os.path.exists(env_path):
    load_dotenv(env_path)
else:
    load_dotenv()

class Settings(BaseModel):
    app_name: str = "STAGE API"
    app_description: str = "Backend API for the STAGE platform — Where Talent Meets Purpose"
    app_version: str = "1.0.0"
    database_path: str = os.getenv(
        "DATABASE_PATH",
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "stage.db"))
    )

    # PostgreSQL 16 + pgvector Foundation (Optional; SQLite remains active)
    database_url: Optional[str] = Field(
        default_factory=lambda: (os.getenv("DATABASE_URL") or "").strip() or None
    )
    pg_pool_size: int = Field(
        default_factory=lambda: max(1, int(os.getenv("PG_POOL_SIZE", "5")))
    )
    pg_max_overflow: int = Field(
        default_factory=lambda: max(0, int(os.getenv("PG_MAX_OVERFLOW", "10")))
    )
    pg_pool_timeout: float = Field(
        default_factory=lambda: max(1.0, float(os.getenv("PG_POOL_TIMEOUT", "30.0")))
    )
    pg_pool_recycle: int = Field(
        default_factory=lambda: max(30, int(os.getenv("PG_POOL_RECYCLE", "1800")))
    )
    cors_origins: list[str] = [
        o.strip()
        for o in os.getenv("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",")
        if o.strip()
    ]
    # Frontend URL for generated verification links
    frontend_url: str = os.getenv("FRONTEND_URL", "http://localhost:3000").rstrip("/")

    # Google Gemini & ADK Model Settings
    gemini_api_key: str | None = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    ai_model: str = os.getenv("STAGE_AI_MODEL", "gemini-2.5-flash")

    # Travel Intelligence — Zero-Cost OSRM Default + Optional Google Routes (Task 25.6 / 25.6.2)
    travel_routing_provider: str = Field(
        default_factory=lambda: (os.getenv("TRAVEL_ROUTING_PROVIDER") or "osrm").strip().lower()
    )
    osrm_base_url: str = Field(
        default_factory=lambda: (os.getenv("OSRM_BASE_URL") or "https://router.project-osrm.org").strip().rstrip("/")
    )
    google_maps_routes_api_key: Optional[str] = Field(
        default_factory=lambda: (os.getenv("GOOGLE_MAPS_ROUTES_API_KEY") or "").strip() or None
    )
    travel_provider_timeout_seconds: float = Field(
        default_factory=lambda: max(1.0, min(30.0, float(os.getenv("TRAVEL_PROVIDER_TIMEOUT_SECONDS", "6.0"))))
    )

    # Gmail OAuth2 & Encrypted Token Storage (Task 21C / 25.7.2)
    google_oauth_client_id: Optional[str] = Field(
        default_factory=lambda: (os.getenv("GOOGLE_OAUTH_CLIENT_ID") or "").strip() or None
    )
    google_oauth_client_secret: Optional[str] = Field(
        default_factory=lambda: (os.getenv("GOOGLE_OAUTH_CLIENT_SECRET") or "").strip() or None
    )
    stage_token_encryption_key: Optional[str] = Field(
        default_factory=lambda: (os.getenv("STAGE_TOKEN_ENCRYPTION_KEY") or "").strip() or None
    )
    allowed_oauth_redirect_uris: list[str] = Field(
        default_factory=lambda: [
            item.strip()
            for item in os.getenv(
                "ALLOWED_OAUTH_REDIRECT_URIS",
                "http://localhost:3000,http://127.0.0.1:3000,http://localhost:8000,http://127.0.0.1:8000",
            ).split(",")
            if item.strip()
        ]
    )
    gmail_api_timeout_seconds: float = Field(
        default_factory=lambda: max(2.0, min(60.0, float(os.getenv("GMAIL_API_TIMEOUT_SECONDS", "15.0"))))
    )
    gmail_max_retries: int = Field(
        default_factory=lambda: max(0, min(5, int(os.getenv("GMAIL_MAX_RETRIES", "2"))))
    )

    # Redis Venue Search Cache
    redis_url: str = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")
    redis_required: bool = os.getenv("REDIS_REQUIRED", "false").lower() in ("true", "1", "yes")
    venue_cache_ttl_seconds: int = int(os.getenv("VENUE_CACHE_TTL_SECONDS", "300"))

    # Apache Kafka Configuration
    stage_env: str = os.getenv("STAGE_ENV", "default").strip().lower()
    kafka_bootstrap_servers: str = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "127.0.0.1:9092")
    kafka_topic: str = os.getenv("KAFKA_TOPIC", "stage.events")
    kafka_notifications_group_id: str = os.getenv("KAFKA_NOTIFICATIONS_GROUP_ID", "")
    kafka_analytics_group_id: str = os.getenv("KAFKA_ANALYTICS_GROUP_ID", "")
    kafka_outbox_poll_interval_seconds: float = float(os.getenv("KAFKA_OUTBOX_POLL_INTERVAL_SECONDS", "0.5"))
    kafka_outbox_batch_size: int = int(os.getenv("KAFKA_OUTBOX_BATCH_SIZE", "50"))
    kafka_enabled: bool = os.getenv("KAFKA_ENABLED", "true").lower() in ("true", "1", "yes")
    kafka_required: bool = os.getenv("KAFKA_REQUIRED", "false").lower() in ("true", "1", "yes")

    @property
    def REDIS_URL(self) -> str:
        return self.redis_url

    @property
    def VENUE_CACHE_TTL_SECONDS(self) -> int:
        return self.venue_cache_ttl_seconds

    @property
    def KAFKA_BOOTSTRAP_SERVERS(self) -> str:
        return self.kafka_bootstrap_servers

    @property
    def KAFKA_TOPIC(self) -> str:
        return self.kafka_topic

    @property
    def FRONTEND_URL(self) -> str:
        return self.frontend_url


def get_frontend_url() -> str:
    """Return validated frontend base URL from FRONTEND_URL env var or Settings default."""
    raw = (os.getenv("FRONTEND_URL") or settings.frontend_url or "http://localhost:3000").strip().rstrip("/")
    if not (raw.startswith("http://") or raw.startswith("https://")):
        raise ValueError(f"Invalid FRONTEND_URL '{raw}': must start with http:// or https://")
    return raw


def get_kafka_consumer_groups() -> tuple[str, str]:
    """Return validated (notifications_group_id, analytics_group_id) isolated by environment.

    - Explicit KAFKA_NOTIFICATIONS_GROUP_ID / KAFKA_ANALYTICS_GROUP_ID overrides take precedence.
    - When STAGE_ENV is 'qa', 'staging', or 'prod', appends '-<env>' (e.g. 'stage-notifications-qa').
    - When STAGE_ENV is unset/'default'/'dev', preserves 'stage-notifications' & 'stage-analytics'.
    """
    env = (os.getenv("STAGE_ENV") or settings.stage_env or "default").strip().lower()
    suffix = f"-{env}" if env in ("qa", "staging", "prod", "production") else ""
    if suffix == "-production":
        suffix = "-prod"

    notif_group = (os.getenv("KAFKA_NOTIFICATIONS_GROUP_ID") or settings.kafka_notifications_group_id or f"stage-notifications{suffix}").strip()
    analytics_group = (os.getenv("KAFKA_ANALYTICS_GROUP_ID") or settings.kafka_analytics_group_id or f"stage-analytics{suffix}").strip()

    if not notif_group or not analytics_group:
        raise ValueError("Kafka consumer group IDs must not be empty.")
    if notif_group == analytics_group:
        raise ValueError(f"Notifications and analytics consumer group IDs must be distinct (got '{notif_group}').")
    if not (os.getenv("KAFKA_TOPIC") or settings.kafka_topic or "").strip():
        raise ValueError("KAFKA_TOPIC must not be empty.")
    return notif_group, analytics_group


def mask_database_url(url: Optional[str]) -> str:
    """Return a log-safe database URL with any embedded password redacted."""
    if not url:
        return "<unset>"
    try:
        parts = urlsplit(url.strip())
        if parts.password is None:
            return url.strip()
        user = parts.username or ""
        host = parts.hostname or ""
        port = f":{parts.port}" if parts.port else ""
        auth = f"{user}:***@" if user else "***@"
        netloc = f"{auth}{host}{port}"
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    except Exception:
        return "<redacted-database-url>"


def get_postgres_database_url(explicit_url: Optional[str] = None) -> Optional[str]:
    """Return normalized postgresql+asyncpg URL from env/settings, or None if unset."""
    raw = (explicit_url if explicit_url is not None else (os.getenv("DATABASE_URL") or settings.database_url or "")).strip()
    if not raw:
        return None
    if raw.startswith("postgres://"):
        return "postgresql+asyncpg://" + raw[len("postgres://"):]
    if raw.startswith("postgresql://"):
        return "postgresql+asyncpg://" + raw[len("postgresql://"):]
    return raw


settings = Settings()
