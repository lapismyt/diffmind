from cryptography.fernet import Fernet
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_JWT_SECRET = "change-me-in-production"
DEFAULT_INTERNAL_TOKEN = "change-me-internal-token"
DEFAULT_TOTP_ENCRYPTION_KEY = "ZGlmZm1pbmQtZGV2LXRvdHAta2V5LTAxMjM0NTY3ODk="


class Settings(BaseSettings):
    environment: str = "development"
    database_url: str
    rabbitmq_url: str
    redis_url: str
    echo_sql: bool = False

    log_level: str = "INFO"
    log_format: str = "text"

    jwt_secret: str = DEFAULT_JWT_SECRET
    totp_encryption_key: str = DEFAULT_TOTP_ENCRYPTION_KEY
    two_factor_challenge_ttl_seconds: int = 300
    two_factor_trusted_device_days: int = 30
    webauthn_rp_id: str | None = None
    webauthn_rp_name: str = "DiffMind"
    webauthn_challenge_ttl_seconds: int = 300
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 30
    refresh_reuse_grace_seconds: int = 5
    cookie_secure: bool = False

    scraper_url: str = "http://scraper:8001"
    internal_token: str = DEFAULT_INTERNAL_TOKEN
    telegram_bot_token: str | None = None
    telegram_bot_username: str = "diffmind_bot"
    frontend_url: str = "http://localhost:8080"

    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_proxy_url: str | None = None
    embedding_base_url: str | None = None
    embedding_api_key: str | None = None
    embedding_model: str | None = None
    embedding_proxy_url: str | None = None

    cors_origins: str = "http://localhost:8080,http://localhost:5173"

    email_verification_enabled: bool = False
    email_verification_token_ttl_minutes: int = 1440
    email_verification_resend_cooldown_seconds: int = 60
    password_reset_enabled: bool = False
    password_reset_ttl_minutes: int = 60
    password_reset_cooldown_seconds: int = 60
    smtp_host: str | None = None
    smtp_from_email: str | None = None

    rate_limit_enabled: bool = True
    rate_limit_fail_closed: bool = True
    rate_limit_login_per_ip_per_minute: int = 10
    rate_limit_login_per_email_per_minute: int = 5
    rate_limit_register_per_ip_per_hour: int = 5
    rate_limit_email_per_ip_per_hour: int = 5
    rate_limit_ai_per_user_per_hour: int = 30
    rate_limit_checks_per_user_per_minute: int = 10
    rate_limit_password_reset_per_ip_per_minute: int = 10
    rate_limit_password_change_per_user_per_minute: int = 10
    rate_limit_refresh_per_ip_per_minute: int = 60
    rate_limit_verify_per_ip_per_minute: int = 10
    rate_limit_2fa_per_ip_per_minute: int = 10
    rate_limit_2fa_per_user_per_minute: int = 5
    rate_limit_2fa_manage_per_user_per_minute: int = 10
    max_pages_per_user: int = 50
    trust_proxy_headers: bool = False
    password_breach_check_enabled: bool = False
    hibp_timeout_seconds: float = 3.0

    metrics_enabled: bool = False
    metrics_token: str | None = None
    otel_traces_enabled: bool = False
    otel_exporter_otlp_endpoint: str = ""
    otel_service_name: str = "diffmind-api"

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    @property
    def cors_origin_list(self) -> list[str]:
        return [
            origin.strip() for origin in self.cors_origins.split(",") if origin.strip()
        ]

    @property
    def telegram_enabled(self) -> bool:
        token = (self.telegram_bot_token or "").strip()
        username = (self.telegram_bot_username or "").strip()
        return bool(token and username)

    @model_validator(mode="after")
    def validate_email_settings(self) -> Settings:
        if (self.email_verification_enabled or self.password_reset_enabled) and (
            not self.smtp_host or not self.smtp_from_email
        ):
            raise ValueError("Email features require SMTP_HOST and SMTP_FROM_EMAIL")
        return self

    @model_validator(mode="after")
    def validate_metrics_settings(self) -> Settings:
        if self.metrics_enabled and not self.metrics_token:
            raise ValueError("METRICS_ENABLED requires METRICS_TOKEN")
        return self

    @model_validator(mode="after")
    def validate_production_settings(self) -> Settings:
        if self.environment.strip().lower() != "production":
            return self
        if (
            len(self.jwt_secret) < 32
            or self.jwt_secret == DEFAULT_JWT_SECRET
            or self.jwt_secret.startswith("replace-with")
        ):
            raise ValueError(
                "JWT_SECRET must be a unique secret of at least 32 characters "
                "in production"
            )
        if (
            len(self.internal_token) < 24
            or self.internal_token == DEFAULT_INTERNAL_TOKEN
            or self.internal_token.startswith("replace-with")
        ):
            raise ValueError(
                "INTERNAL_TOKEN must be a unique secret of at least 24 characters "
                "in production"
            )
        if (
            self.totp_encryption_key.startswith("replace-with")
            or self.totp_encryption_key == DEFAULT_TOTP_ENCRYPTION_KEY
        ):
            raise ValueError(
                "TOTP_ENCRYPTION_KEY must be a unique Fernet key in production"
            )
        try:
            Fernet(self.totp_encryption_key.encode())
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "TOTP_ENCRYPTION_KEY must be a valid Fernet key in production"
            ) from exc
        if not self.cookie_secure:
            raise ValueError("COOKIE_SECURE must be true in production")
        if not self.rate_limit_fail_closed:
            raise ValueError("RATE_LIMIT_FAIL_CLOSED must remain true in production")
        return self


settings = Settings()
