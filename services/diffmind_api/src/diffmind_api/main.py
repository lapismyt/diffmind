import logging
import secrets
import time
import uuid
from contextlib import asynccontextmanager

from diffmind_core.logging import configure_logging, request_id_var
from diffmind_core.tracing import configure_tracing
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text

from diffmind_api import metrics as api_metrics
from diffmind_api.db import async_engine
from diffmind_api.metrics import HTTP_DURATION, HTTP_REQUESTS
from diffmind_api.models import StatusResponse
from diffmind_api.redis_client import close_redis, redis
from diffmind_api.routers import (
    admin,
    auth,
    changes,
    features,
    folders,
    internal,
    pages,
    passkeys,
    tags,
    users,
)
from diffmind_api.settings import settings

configure_logging("api", settings.log_level, settings.log_format)
logger = logging.getLogger(__name__)

EXEMPT_FROM_JSON_ENFORCEMENT = {"/metrics", "/health", "/ready"}
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    await close_redis()
    await async_engine.dispose()


app = FastAPI(title="diffmind-api-v1", lifespan=lifespan)
_trace_provider = configure_tracing(
    service_name=settings.otel_service_name,
    enabled=settings.otel_traces_enabled,
    endpoint=settings.otel_exporter_otlp_endpoint,
)
if _trace_provider is not None:
    FastAPIInstrumentor.instrument_app(app, tracer_provider=_trace_provider)
    SQLAlchemyInstrumentor().instrument(
        engine=async_engine.sync_engine, tracer_provider=_trace_provider
    )

FIELD_LABELS = {
    "email": "Email",
    "password": "Password",
    "new_password": "New password",
    "current_password": "Current password",
    "url": "URL",
    "selector": "Selector",
    "interval_seconds": "Check interval",
    "ignore_patterns": "Ignore patterns",
    "question": "Question",
    "token": "Token",
    "timezone": "Time zone",
    "name": "Name",
    "color": "Color",
    "tag_ids": "Tags",
    "display_name": "Display name",
    "folder_id": "Folder",
    "page_ids": "Pages",
    "action": "Action",
}


def _validation_detail(exc: RequestValidationError) -> str:
    errors = exc.errors()
    if not errors:
        return "Invalid request"
    error = errors[0]
    loc = [
        str(part)
        for part in error.get("loc", ())
        if part not in ("body", "query", "path", "header")
    ]
    field = loc[-1] if loc else ""
    label = FIELD_LABELS.get(field, field or "Request")
    if error.get("type") == "value_error" and field == "email":
        return "Enter a valid email address"
    ctx = error.get("ctx") or {}
    if error.get("type") == "string_too_short" and "min_length" in ctx:
        return f"{label} must be at least {ctx['min_length']} characters"
    if error.get("type") == "string_too_long" and "max_length" in ctx:
        return f"{label} must be at most {ctx['max_length']} characters"
    msg = str(error.get("msg", "Invalid value"))
    if msg.startswith("Value error, "):
        msg = msg.removeprefix("Value error, ")
    if field:
        return f"{label}: {msg}"
    return msg


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={"detail": _validation_detail(exc)},
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    request_id = getattr(request.state, "request_id", None)
    logger.error(
        "Unhandled error while processing %s %s",
        request.method,
        request.url.path,
        exc_info=exc,
        extra={"request_id": request_id},
    )
    headers = dict(SECURITY_HEADERS)
    if request_id:
        headers["X-Request-ID"] = str(request_id)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
        headers=headers,
    )


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def apply_forwarded_prefix(request, call_next):
    prefix = request.headers.get("x-forwarded-prefix", "").rstrip("/")
    if prefix:
        request.scope["root_path"] = prefix
    return await call_next(request)


@app.middleware("http")
async def enforce_json(request, call_next):
    if request.url.path in EXEMPT_FROM_JSON_ENFORCEMENT:
        return await call_next(request)

    from diffmind_api.models import ErrorResponse

    accept = request.headers.get("accept", "*/*")
    if "application/json" not in accept and "*/*" not in accept:
        return JSONResponse(
            status_code=406,
            content=ErrorResponse(
                detail="Only application/json responses are supported"
            ).model_dump(),
        )

    if request.method not in ("GET", "HEAD"):
        content_length = request.headers.get("content-length")
        if content_length is not None and content_length != "0":
            content_type = request.headers.get("content-type", "")
            if not content_type.startswith("application/json"):
                return JSONResponse(
                    status_code=415,
                    content=ErrorResponse(
                        detail="Only application/json request bodies are supported"
                    ).model_dump(),
                )
    return await call_next(request)


@app.middleware("http")
async def request_context(request: Request, call_next):
    incoming = request.headers.get("x-request-id")
    request_id = (
        incoming.strip()[:128]
        if incoming and all(c.isalnum() or c in "-_." for c in incoming.strip())
        else uuid.uuid4().hex
    )
    token = request_id_var.set(request_id)
    request.state.request_id = request_id
    started = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
    finally:
        duration = time.perf_counter() - started
        route = request.scope.get("route")
        route_path = getattr(route, "path", "unmatched")
        if request.url.path not in ("/metrics",):
            HTTP_REQUESTS.labels(
                method=request.method, route=route_path, status=str(status_code)
            ).inc()
            HTTP_DURATION.labels(method=request.method, route=route_path).observe(
                duration
            )
        logger.info(
            "%s %s -> %s in %.1fms",
            request.method,
            request.url.path,
            status_code,
            duration * 1000,
        )
        request_id_var.reset(token)
    response.headers["X-Request-ID"] = request_id
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


@app.get("/health", response_model=StatusResponse)
async def health() -> StatusResponse:
    return StatusResponse(ok=True)


@app.get("/ready")
async def ready() -> JSONResponse:
    checks: dict[str, str] = {}
    ok = True
    try:
        async with async_engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        checks["postgres"] = "ok"
    except Exception:
        logger.exception("Readiness check failed for PostgreSQL")
        checks["postgres"] = "error"
        ok = False
    try:
        await redis.ping()
        checks["redis"] = "ok"
    except Exception:
        logger.exception("Readiness check failed for Redis")
        checks["redis"] = "error"
        ok = False

    # RabbitMQ and the scraper are not needed to serve API requests directly,
    # so they are reported for diagnostics without failing readiness.
    try:
        import aio_pika

        connection = await aio_pika.connect(settings.rabbitmq_url, timeout=2)
        await connection.close()
        checks["rabbitmq"] = "ok"
    except Exception:
        logger.exception("Readiness check failed for RabbitMQ")
        checks["rabbitmq"] = "error"
    try:
        import httpx

        async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
            response = await client.get(settings.scraper_url.rstrip("/") + "/health")
            response.raise_for_status()
        checks["scraper"] = "ok"
    except Exception:
        logger.exception("Readiness check failed for scraper")
        checks["scraper"] = "error"
    return JSONResponse(
        status_code=200 if ok else 503, content={"ok": ok, "checks": checks}
    )


@app.get("/metrics")
async def metrics(request: Request):
    if not settings.metrics_enabled:
        return JSONResponse(status_code=404, content={"detail": "Not found"})
    if settings.metrics_token:
        header = request.headers.get("authorization", "")
        expected = f"Bearer {settings.metrics_token}"
        if not secrets.compare_digest(header, expected):
            return JSONResponse(status_code=401, content={"detail": "Unauthorized"})
    return Response(
        content=generate_latest(api_metrics.REGISTRY),
        media_type=CONTENT_TYPE_LATEST,
    )


app.include_router(auth.router)
app.include_router(passkeys.router)
app.include_router(features.router)
app.include_router(users.router)
app.include_router(pages.router)
app.include_router(folders.router)
app.include_router(tags.router)
app.include_router(changes.router)
app.include_router(internal.router)
app.include_router(admin.router)
