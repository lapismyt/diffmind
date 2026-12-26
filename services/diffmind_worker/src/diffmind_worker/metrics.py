import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

REGISTRY = CollectorRegistry()

PAGE_CHECKS = Counter(
    "diffmind_page_checks_total",
    "Page check attempts",
    ["status"],
    registry=REGISTRY,
)
PAGE_CHECK_DURATION = Histogram(
    "diffmind_page_check_duration_seconds",
    "Page check duration in seconds",
    registry=REGISTRY,
)
CHANGES_CREATED = Counter(
    "diffmind_changes_created_total",
    "Changes recorded by the worker",
    registry=REGISTRY,
)
LLM_REQUESTS = Counter(
    "diffmind_llm_requests_total",
    "LLM requests made by the worker",
    ["operation", "status"],
    registry=REGISTRY,
)
LLM_DURATION = Histogram(
    "diffmind_llm_request_duration_seconds",
    "LLM request duration in seconds",
    ["operation"],
    registry=REGISTRY,
)
NOTIFICATIONS = Counter(
    "diffmind_notifications_total",
    "Telegram notification delivery outcomes",
    ["status"],
    registry=REGISTRY,
)
DIGESTS = Counter(
    "diffmind_notification_digests_total",
    "Telegram digest delivery outcomes",
    ["status"],
    registry=REGISTRY,
)
EMAILS = Counter(
    "diffmind_emails_total",
    "Email delivery outcomes",
    ["kind", "status"],
    registry=REGISTRY,
)
SCHEDULER_DISPATCHED = Counter(
    "diffmind_scheduler_dispatched_total",
    "Tasks published by the scheduler",
    ["queue"],
    registry=REGISTRY,
)
DUE_PAGES = Gauge(
    "diffmind_due_pages",
    "Pages currently due for a check",
    registry=REGISTRY,
)
PENDING_NOTIFICATIONS = Gauge(
    "diffmind_pending_notifications",
    "Changes waiting for notification delivery",
    registry=REGISTRY,
)
PENDING_DIGESTS = Gauge(
    "diffmind_pending_digests",
    "Digests waiting for delivery",
    registry=REGISTRY,
)
PENDING_EMAILS = Gauge(
    "diffmind_pending_emails",
    "Emails waiting for delivery",
    registry=REGISTRY,
)
EMBEDDINGS = Counter(
    "diffmind_embeddings_total",
    "Embedding generation outcomes",
    ["status"],
    registry=REGISTRY,
)
EMBEDDING_DURATION = Histogram(
    "diffmind_embedding_duration_seconds",
    "Embedding generation duration in seconds",
    registry=REGISTRY,
)
PENDING_EMBEDDINGS = Gauge(
    "diffmind_pending_embeddings",
    "Changes waiting for embedding generation",
    registry=REGISTRY,
)
RETENTION_DELETED = Counter(
    "diffmind_retention_deleted_total",
    "Rows removed by the retention job",
    ["kind"],
    registry=REGISTRY,
)


class _MetricsHandler(BaseHTTPRequestHandler):
    token: str | None = None

    def log_message(self, format: str, *args) -> None:  # noqa: A002, ARG002
        return

    def _authorized(self) -> bool:
        if not self.token:
            return True
        header = self.headers.get("Authorization", "")
        return secrets.compare_digest(header, f"Bearer {self.token}")

    def do_GET(self) -> None:
        if self.path.split("?", 1)[0] != "/metrics":
            self.send_response(404)
            self.end_headers()
            return
        if not self._authorized():
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            body = b'{"detail":"Unauthorized"}'
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = generate_latest(REGISTRY)
        self.send_response(200)
        self.send_header("Content-Type", CONTENT_TYPE_LATEST)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def start_metrics_server(port: int, token: str | None = None) -> ThreadingHTTPServer:
    handler = type("MetricsHandler", (_MetricsHandler,), {"token": token})
    server = ThreadingHTTPServer(("0.0.0.0", port), handler)  # noqa: S104
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server
