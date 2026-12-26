import pytest
from cryptography.fernet import Fernet
from diffmind_api.settings import (
    DEFAULT_INTERNAL_TOKEN,
    DEFAULT_JWT_SECRET,
    DEFAULT_TOTP_ENCRYPTION_KEY,
    Settings,
)
from pydantic import ValidationError

BASE_PRODUCTION = {
    "ENVIRONMENT": "production",
    "DATABASE_URL": "postgresql+asyncpg://u:p@localhost/db",
    "RABBITMQ_URL": "amqp://u:p@localhost//",
    "REDIS_URL": "redis://localhost:6379/0",
    "JWT_SECRET": "a" * 40,
    "INTERNAL_TOKEN": "b" * 32,
    "COOKIE_SECURE": "true",
    "RATE_LIMIT_FAIL_CLOSED": "true",
}


def production_settings(monkeypatch, **overrides: str) -> Settings:
    values = dict(BASE_PRODUCTION)
    values["TOTP_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
    values.update(overrides)
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    return Settings(_env_file=None)


def test_development_settings_allow_local_defaults(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")
    monkeypatch.setenv("RABBITMQ_URL", "amqp://u:p@localhost//")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    settings = Settings(_env_file=None)
    assert settings.environment == "development"


def test_production_settings_accept_strong_configuration(monkeypatch):
    settings = production_settings(monkeypatch)
    assert settings.environment == "production"
    assert settings.cookie_secure is True


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("JWT_SECRET", DEFAULT_JWT_SECRET),
        ("JWT_SECRET", "short"),
        ("JWT_SECRET", "replace-with-a-long-random-string"),
        ("INTERNAL_TOKEN", DEFAULT_INTERNAL_TOKEN),
        ("INTERNAL_TOKEN", "too-short"),
        ("INTERNAL_TOKEN", "replace-with-an-internal-service-token"),
        ("TOTP_ENCRYPTION_KEY", DEFAULT_TOTP_ENCRYPTION_KEY),
        ("TOTP_ENCRYPTION_KEY", "replace-with-a-fernet-key"),
        ("TOTP_ENCRYPTION_KEY", "not-a-valid-fernet-key"),
        ("COOKIE_SECURE", "false"),
        ("RATE_LIMIT_FAIL_CLOSED", "false"),
    ],
)
def test_production_settings_reject_unsafe_configuration(monkeypatch, field, value):
    with pytest.raises(ValidationError):
        production_settings(monkeypatch, **{field: value})
