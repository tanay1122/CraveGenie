"""Application settings loaded from environment variables (.env supported)."""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "backend/.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Runtime ---
    app_name: str = "CraveGenie"
    env: str = "development"  # development | test | production
    auto_create_tables: bool | None = None  # default: True for sqlite, False otherwise
    # On startup, idempotently seed the dataset when catalog tables are empty/incomplete.
    # Safe on every boot: skipped when all three catalog tables already match dataset counts,
    # and never touches user, cart, or order data.
    seed_on_startup: bool = True

    # --- Database ---
    # Local/test/fallback: sqlite+aiosqlite:///./cravegenie.db or postgresql+asyncpg://...
    # Production AWS Amplify Managed PostgreSQL: leave DATABASE_URL unset and configure
    # AMPLIFY_DB_* + AWS credentials; the password is minted at runtime (never stored).
    database_url: str | None = None
    amplify_db_branch_arn: str | None = None
    amplify_db_host: str | None = None
    amplify_db_port: int = 5432
    amplify_db_name: str | None = None
    amplify_db_user: str = "amplify_admin"
    amplify_db_env: str = "production"
    # Optional explicit token (tests / manual runs). Prefer CLI-minted tokens.
    amplify_db_password: str | None = None
    amplify_db_token_command: str | None = None  # default: aws amplifygen3 db token --env <env> --output json
    aws_region: str | None = None
    db_token_refresh_seconds: int = 2700  # must stay < 3600 (token lifetime)
    db_pool_size: int = 5
    db_max_overflow: int = 5
    db_pool_recycle_seconds: int = 1800
    db_sql_echo: bool = False

    # --- Auth / sessions ---
    token_ttl_days: int = 7
    cookie_name: str = "cg_session"
    cookie_secure: bool = True
    cookie_samesite: str = "lax"
    argon2_time_cost: int = 2
    argon2_memory_cost_kib: int = 65536
    argon2_parallelism: int = 2
    login_rate_limit_per_min: int = 10
    signup_rate_limit_per_min: int = 5
    eval_token_rate_limit_per_min: int = 600

    # --- Ordering rules ---
    confirmation_ttl_seconds: int = 600
    high_value_threshold: int = 2000
    avg_travel_speed_kmph: float = 25.0
    order_accept_seconds: int = 30
    order_prepare_seconds: int = 90
    order_dispatch_seconds: int = 180
    order_deliver_seconds: int = 300

    # --- Streaming / live updates ---
    chat_stream_chunk_delay_ms: int = 14  # 0 disables inter-chunk delay (tests)
    order_stream_poll_seconds: float = 2.0
    order_stream_max_seconds: float = 360.0

    # --- Frontend / CORS ---
    cors_origins: str = ""  # comma-separated; same-origin rewrites need no CORS
    max_body_bytes: int = 262_144

    # --- Agent / LLM (optional; deterministic planner works without any key) ---
    llm_provider: str = "none"
    llm_model: str | None = None
    llm_api_key: str | None = None

    @property
    def use_amplify_db(self) -> bool:
        return not self.database_url and bool(self.amplify_db_host)

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        if self.use_amplify_db:
            return "postgresql+asyncpg://"
        return "sqlite+aiosqlite:///./cravegenie.db"

    @property
    def is_postgres(self) -> bool:
        url = self.resolved_database_url
        return url.startswith("postgresql")

    @property
    def should_auto_create(self) -> bool:
        if self.auto_create_tables is not None:
            return self.auto_create_tables
        return not self.is_postgres

    @property
    def allowed_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
