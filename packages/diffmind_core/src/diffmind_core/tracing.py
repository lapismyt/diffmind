from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

_configured_providers: list[TracerProvider] = []


def configure_tracing(
    *, service_name: str, enabled: bool, endpoint: str
) -> TracerProvider | None:
    """Configure OTLP/HTTP tracing for a service when tracing is enabled."""
    if _configured_providers:
        return _configured_providers[0]
    if not enabled or not endpoint.strip():
        return None
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    exporter = OTLPSpanExporter(endpoint=endpoint.rstrip("/"))
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    HTTPXClientInstrumentor().instrument(tracer_provider=provider)
    _configured_providers.append(provider)
    return provider
