import logging

import httpx
import pytest
from diffmind_api.main import app
from diffmind_api.redis_client import redis as api_redis
from diffmind_api.settings import settings as api_settings
from diffmind_core.logging import JsonFormatter, request_id_var


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as http_client:
        yield http_client


async def register(client: httpx.AsyncClient, email: str):
    created = await client.post(
        "/auth/register", json={"email": email, "password": "password123"}
    )
    assert created.status_code == 201, created.text
    login = await client.post(
        "/auth/login", json={"email": email, "password": "password123"}
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


@pytest.mark.asyncio
async def test_login_rate_limit_returns_429_with_retry_after(client, monkeypatch):
    monkeypatch.setattr(api_settings, "rate_limit_login_per_ip_per_minute", 2)
    monkeypatch.setattr(api_settings, "rate_limit_login_per_email_per_minute", 10)
    monkeypatch.setattr(api_settings, "rate_limit_register_per_ip_per_hour", 100)
    for _ in range(2):
        response = await client.post(
            "/auth/login",
            json={"email": "blocked@example.com", "password": "wrong-password"},
        )
        assert response.status_code == 401
    blocked = await client.post(
        "/auth/login",
        json={"email": "blocked@example.com", "password": "wrong-password"},
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) > 0


@pytest.mark.asyncio
async def test_rate_limit_fails_closed_when_redis_is_unavailable(client, monkeypatch):
    monkeypatch.setattr(api_settings, "rate_limit_login_per_ip_per_minute", 1)
    monkeypatch.setattr(api_settings, "rate_limit_login_per_email_per_minute", 10)

    async def broken_eval(*args, **kwargs):
        from redis.exceptions import ConnectionError as RedisConnectionError

        raise RedisConnectionError("redis down")

    monkeypatch.setattr(api_redis, "eval", broken_eval)
    for _ in range(2):
        response = await client.post(
            "/auth/login",
            json={"email": "closed@example.com", "password": "wrong-password"},
        )
        assert response.status_code == 503

    monkeypatch.setattr(api_settings, "rate_limit_fail_closed", False)
    response = await client.post(
        "/auth/login",
        json={"email": "closed@example.com", "password": "wrong-password"},
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_page_quota_and_manual_check_rate_limit(client, monkeypatch):
    monkeypatch.setattr(api_settings, "rate_limit_register_per_ip_per_hour", 100)
    monkeypatch.setattr(api_settings, "max_pages_per_user", 1)
    monkeypatch.setattr(api_settings, "rate_limit_checks_per_user_per_minute", 1)
    headers = await register(client, "quota@example.com")

    created = await client.post(
        "/pages", headers=headers, json={"url": "https://example.com/one"}
    )
    assert created.status_code == 201
    page_id = created.json()["id"]
    over_quota = await client.post(
        "/pages", headers=headers, json={"url": "https://example.com/two"}
    )
    assert over_quota.status_code == 409
    assert "Page limit" in over_quota.json()["detail"]

    first_check = await client.post(f"/pages/{page_id}/check", headers=headers)
    assert first_check.status_code == 202
    second_check = await client.post(f"/pages/{page_id}/check", headers=headers)
    assert second_check.status_code == 429

    deleted = await client.delete(f"/pages/{page_id}", headers=headers)
    assert deleted.status_code == 204
    recreated = await client.post(
        "/pages", headers=headers, json={"url": "https://example.com/three"}
    )
    assert recreated.status_code == 201


@pytest.mark.asyncio
async def test_ai_quota_applies_even_when_llm_not_configured(client, monkeypatch):
    monkeypatch.setattr(api_settings, "rate_limit_register_per_ip_per_hour", 100)
    monkeypatch.setattr(api_settings, "rate_limit_ai_per_user_per_hour", 1)
    monkeypatch.setattr(api_settings, "llm_base_url", None)
    headers = await register(client, "aiq@example.com")
    page = await client.post(
        "/pages", headers=headers, json={"url": "https://example.com/ai"}
    )
    page_id = page.json()["id"]
    first = await client.post(
        f"/pages/{page_id}/ask", headers=headers, json={"question": "What changed?"}
    )
    assert first.status_code == 503
    second = await client.post(
        f"/pages/{page_id}/ask", headers=headers, json={"question": "What changed?"}
    )
    assert second.status_code == 429


@pytest.mark.asyncio
async def test_ready_checks_dependencies_and_metrics_are_protected(client, monkeypatch):
    ready = await client.get("/ready")
    assert ready.status_code == 200
    body = ready.json()
    assert body["ok"] is True
    assert body["checks"]["postgres"] == "ok"
    assert body["checks"]["redis"] == "ok"
    assert set(body["checks"]) == {"postgres", "redis", "rabbitmq", "scraper"}

    async def broken_ping():
        raise RuntimeError("redis down")

    monkeypatch.setattr(api_redis, "ping", broken_ping)
    not_ready = await client.get("/ready")
    assert not_ready.status_code == 503
    assert not_ready.json()["checks"]["redis"] == "error"
    assert "redis down" not in not_ready.text
    monkeypatch.undo()

    monkeypatch.setattr(api_settings, "metrics_enabled", True)
    monkeypatch.setattr(api_settings, "metrics_token", "secret-metrics-token")
    unauthorized = await client.get("/metrics")
    assert unauthorized.status_code == 401
    metrics_response = await client.get(
        "/metrics", headers={"Authorization": "Bearer secret-metrics-token"}
    )
    assert metrics_response.status_code == 200
    assert "diffmind_http_requests_total" in metrics_response.text

    monkeypatch.setattr(api_settings, "metrics_enabled", False)
    disabled = await client.get("/metrics")
    assert disabled.status_code == 404


@pytest.mark.asyncio
async def test_request_id_header_is_propagated(client):
    response = await client.get("/health", headers={"X-Request-ID": "req-abc-123"})
    assert response.headers["X-Request-ID"] == "req-abc-123"
    generated = await client.get("/health")
    assert generated.headers.get("X-Request-ID")


@pytest.mark.asyncio
async def test_security_headers_and_json_internal_error_response(monkeypatch):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "no-referrer"

    def broken_client():
        raise RuntimeError("secret internal failure detail")

    monkeypatch.setattr("diffmind_api.routers.features.get_llm_client", broken_client)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        failed = await client.get(
            "/features", headers={"X-Request-ID": "req-error-500"}
        )
    assert failed.status_code == 500
    assert failed.json() == {"detail": "Internal server error"}
    assert "secret internal failure detail" not in failed.text
    assert failed.headers["X-Request-ID"] == "req-error-500"
    assert failed.headers["X-Content-Type-Options"] == "nosniff"


def test_json_log_formatter_includes_context():
    token = request_id_var.set("req-123")
    try:
        record = logging.LogRecord("test", logging.INFO, __file__, 1, "hello", (), None)
        output = JsonFormatter("api").format(record)
    finally:
        request_id_var.reset(token)
    assert '"service": "api"' in output
    assert '"request_id": "req-123"' in output
    assert '"message": "hello"' in output
