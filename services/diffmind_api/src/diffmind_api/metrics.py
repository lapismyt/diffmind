from prometheus_client import CollectorRegistry, Counter, Histogram

REGISTRY = CollectorRegistry()

HTTP_REQUESTS = Counter(
    "diffmind_http_requests_total",
    "HTTP requests handled by the API",
    ["method", "route", "status"],
    registry=REGISTRY,
)
HTTP_DURATION = Histogram(
    "diffmind_http_request_duration_seconds",
    "HTTP request duration in seconds",
    ["method", "route"],
    registry=REGISTRY,
)
LLM_REQUESTS = Counter(
    "diffmind_llm_requests_total",
    "LLM requests made by the API",
    ["operation", "status"],
    registry=REGISTRY,
)
LLM_DURATION = Histogram(
    "diffmind_llm_request_duration_seconds",
    "LLM request duration in seconds",
    ["operation"],
    registry=REGISTRY,
)
