from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str
    rabbitmq_url: str
    redis_url: str
    echo_sql: bool = False
    log_level: str = "INFO"
    log_format: str = "text"
    metrics_enabled: bool = False
    metrics_token: str | None = None
    worker_metrics_port: int = 9100
    scheduler_metrics_port: int = 9101
    otel_traces_enabled: bool = False
    otel_exporter_otlp_endpoint: str = ""
    otel_service_name: str = "diffmind-worker"

    retention_enabled: bool = True
    retention_days: int = 180
    retention_max_changes_per_page: int = 500
    retention_interval_seconds: int = 3600
    retention_batch_size: int = 1000

    scraper_url: str = "http://scraper:8001"
    totp_encryption_key: str = "ZGlmZm1pbmQtZGV2LXRvdHAta2V5LTAxMjM0NTY3ODk="
    telegram_bot_token: str | None = None
    frontend_url: str = "http://localhost:8080"

    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_proxy_url: str | None = None
    embedding_base_url: str | None = None
    embedding_api_key: str | None = None
    embedding_model: str | None = None
    embedding_proxy_url: str | None = None
    embedding_batch_size: int = 20
    embedding_max_attempts: int = 5
    embedding_retry_base_seconds: int = 60
    embedding_max_input_chars: int = 8000

    scheduler_interval_seconds: float = 5.0
    scheduler_batch_size: int = 50

    page_lock_ttl_seconds: int = 180
    page_retry_base_seconds: int = 60
    notification_max_attempts: int = 5
    notification_retry_base_seconds: int = 60
    webhook_timeout_seconds: float = 10.0
    webhook_allow_private_networks: bool = False

    email_verification_enabled: bool = False
    password_reset_enabled: bool = False
    email_max_attempts: int = 5
    email_retry_base_seconds: int = 60
    email_lock_ttl_seconds: int = 180
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from_email: str | None = None
    smtp_from_name: str = "DiffMind"
    smtp_starttls: bool = True
    smtp_ssl: bool = False
    smtp_timeout_seconds: float = 15.0

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    @model_validator(mode="after")
    def validate_metrics(self) -> Settings:
        if self.metrics_enabled and not self.metrics_token:
            raise ValueError("METRICS_ENABLED requires METRICS_TOKEN")
        return self

    @model_validator(mode="after")
    def validate_smtp(self) -> Settings:
        if (self.email_verification_enabled or self.password_reset_enabled) and (
            not self.smtp_host or not self.smtp_from_email
        ):
            raise ValueError("Email features require SMTP_HOST and SMTP_FROM_EMAIL")
        if self.smtp_starttls and self.smtp_ssl:
            raise ValueError("SMTP_STARTTLS and SMTP_SSL cannot both be enabled")
        return self


settings = Settings()
