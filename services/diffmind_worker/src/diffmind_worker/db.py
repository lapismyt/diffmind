from diffmind_core.tracing import configure_tracing
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from diffmind_worker.settings import settings

async_engine = create_async_engine(
    settings.database_url,
    pool_pre_ping=True,
    echo=settings.echo_sql,
)
async_session_maker = async_sessionmaker(
    bind=async_engine,
    autoflush=False,
    expire_on_commit=False,
    future=True,
)

__all__ = ["AsyncSession", "async_engine", "async_session_maker"]

_trace_provider = configure_tracing(
    service_name=settings.otel_service_name,
    enabled=settings.otel_traces_enabled,
    endpoint=settings.otel_exporter_otlp_endpoint,
)
if _trace_provider is not None:
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

    SQLAlchemyInstrumentor().instrument(
        engine=async_engine.sync_engine, tracer_provider=_trace_provider
    )
