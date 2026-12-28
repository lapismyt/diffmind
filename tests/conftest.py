import os

# Configure the application before importing any diffmind module, because settings
# objects are created at import time.
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://diffmind:diffmind@localhost:5432/diffmind"
)
os.environ.setdefault("RABBITMQ_URL", "amqp://diffmind:diffmind@localhost:5672//")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-at-least-32-bytes-long")
os.environ.setdefault("INTERNAL_TOKEN", "test-internal-token")

import asyncio
import hashlib
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from diffmind_api.settings import settings as api_settings
from diffmind_worker.db import async_engine
from diffmind_worker.lock import redis as worker_redis
from diffmind_worker.settings import settings as worker_settings
from sqlalchemy import text


@pytest.fixture(autouse=True)
async def clean_state():
    statement = text(
        "TRUNCATE TABLE users, folders, tracked_pages, snapshots, changes, "
        "email_messages, notification_digests, tags, page_tags, refresh_sessions, "
        "recovery_codes, change_embeddings, trusted_devices, audit_events, "
        "webauthn_credentials "
        "RESTART IDENTITY CASCADE"
    )
    async with async_engine.begin() as connection:
        await connection.execute(statement)
    await worker_redis.flushdb()
    yield
    async with async_engine.begin() as connection:
        await connection.execute(statement)
    await worker_redis.flushdb()


@pytest.fixture
def fake_services(monkeypatch):
    state: dict[str, Any] = {
        "content": "Price: 100\nUpdated: 10:00",
        "selector_content": "Price: 100\nUpdated: 10:00",
        "calls": [],
        "llm_calls": [],
        "embedding_calls": [],
        "embedding_fail": False,
        "delay": 0.0,
        "fail_status": None,
        "fail_code": None,
        "llm_fail": False,
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            return json.loads(self.rfile.read(length) or b"{}")

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            payload = self._read_json()
            if self.path == "/check":
                state["calls"].append(payload)
                if state["delay"]:
                    import time

                    time.sleep(state["delay"])
                if state["fail_status"]:
                    error = {"message": "boom"}
                    if state.get("fail_code"):
                        error["code"] = state["fail_code"]
                    self._send_json(state["fail_status"], {"error": error})
                    return

                patterns = [
                    re.compile(item) for item in payload.get("ignore_patterns") or []
                ]
                content = "\n".join(
                    line
                    for line in state["content"].splitlines()
                    if not any(pattern.search(line) for pattern in patterns)
                )
                previous = payload.get("previous_content")
                changed = previous is not None and previous != content
                diff = None
                if changed:
                    diff = (
                        "--- previous\n"
                        "+++ current\n"
                        "@@ -1 +1 @@\n"
                        f"-{previous}\n"
                        f"+{content}\n"
                    )
                self._send_json(
                    200,
                    {
                        "final_url": payload["url"],
                        "title": "Fake title",
                        "content": content,
                        "content_hash": hashlib.sha256(content.encode()).hexdigest(),
                        "changed": changed,
                        "diff": diff,
                    },
                )
                return

            if self.path == "/v1/embeddings":
                state["embedding_calls"].append(payload)
                if state["embedding_fail"]:
                    self._send_json(500, {"error": "embeddings unavailable"})
                    return
                inputs = payload.get("input")
                if isinstance(inputs, str):
                    inputs = [inputs]
                vectors = []
                for text in inputs or []:
                    lowered = str(text).lower()
                    vector = [
                        1.0 if "price" in lowered else 0.0,
                        1.0 if "title" in lowered else 0.0,
                        1.0 if "stock" in lowered else 0.0,
                        0.1,
                    ]
                    vector.extend([0.0] * (1536 - len(vector)))
                    vectors.append(vector)
                self._send_json(
                    200,
                    {
                        "data": [
                            {"index": index, "embedding": vector}
                            for index, vector in enumerate(vectors)
                        ],
                        "model": payload.get("model"),
                    },
                )
                return

            if self.path == "/v1/chat/completions":
                state["llm_calls"].append(payload)
                if state["llm_fail"]:
                    self._send_json(500, {"error": "llm unavailable"})
                    return
                system = payload["messages"][0]["content"].lower()
                answer = "Fake answer." if "assistant" in system else "Fake summary."
                self._send_json(
                    200,
                    {
                        "choices": [
                            {"message": {"role": "assistant", "content": answer}}
                        ]
                    },
                )
                return

            self._send_json(404, {"error": "not found"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"

    monkeypatch.setattr(worker_settings, "scraper_url", base_url)
    monkeypatch.setattr(api_settings, "scraper_url", base_url)
    monkeypatch.setattr(worker_settings, "llm_base_url", f"{base_url}/v1")
    monkeypatch.setattr(worker_settings, "llm_api_key", "test-key")
    monkeypatch.setattr(worker_settings, "llm_model", "fake-model")
    monkeypatch.setattr(worker_settings, "llm_proxy_url", None)
    monkeypatch.setattr(worker_settings, "telegram_bot_token", None)

    monkeypatch.setattr(api_settings, "llm_base_url", f"{base_url}/v1")
    monkeypatch.setattr(api_settings, "llm_api_key", "test-key")
    monkeypatch.setattr(api_settings, "llm_model", "fake-model")
    monkeypatch.setattr(api_settings, "llm_proxy_url", None)
    monkeypatch.setattr(worker_settings, "embedding_base_url", f"{base_url}/v1")
    monkeypatch.setattr(worker_settings, "embedding_api_key", "test-key")
    monkeypatch.setattr(worker_settings, "embedding_model", "fake-embedding")
    monkeypatch.setattr(worker_settings, "embedding_proxy_url", None)
    monkeypatch.setattr(worker_settings, "embedding_batch_size", 20)
    monkeypatch.setattr(worker_settings, "embedding_max_attempts", 3)
    monkeypatch.setattr(worker_settings, "embedding_retry_base_seconds", 60)
    monkeypatch.setattr(api_settings, "embedding_base_url", f"{base_url}/v1")
    monkeypatch.setattr(api_settings, "embedding_api_key", "test-key")
    monkeypatch.setattr(api_settings, "embedding_model", "fake-embedding")
    monkeypatch.setattr(api_settings, "embedding_proxy_url", None)

    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
async def fake_smtp(monkeypatch):
    """Minimal in-process ESMTP server that records delivered messages."""
    state: dict[str, Any] = {"messages": []}

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        writer.write(b"220 fake-smtp ready\r\n")
        await writer.drain()
        in_data = False
        chunks: list[bytes] = []
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                if in_data:
                    if line in (b".\r\n", b".\n"):
                        in_data = False
                        state["messages"].append(b"".join(chunks))
                        chunks = []
                        writer.write(b"250 2.0.0 queued\r\n")
                    else:
                        if line.startswith(b".."):
                            line = line[1:]
                        chunks.append(line)
                    await writer.drain()
                    continue

                command = line.decode(errors="replace").strip()
                upper = command.upper()
                if upper.startswith(("EHLO", "HELO")):
                    writer.write(b"250-fake-smtp\r\n250 SIZE 10485760\r\n")
                elif upper.startswith("DATA"):
                    in_data = True
                    writer.write(b"354 End data with <CR><LF>.<CR><LF>\r\n")
                elif upper.startswith("QUIT"):
                    writer.write(b"221 Bye\r\n")
                    await writer.drain()
                    break
                else:
                    writer.write(b"250 OK\r\n")
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setattr(worker_settings, "smtp_host", "127.0.0.1")
    monkeypatch.setattr(worker_settings, "smtp_port", port)
    monkeypatch.setattr(worker_settings, "smtp_username", None)
    monkeypatch.setattr(worker_settings, "smtp_password", None)
    monkeypatch.setattr(worker_settings, "smtp_from_email", "noreply@diffmind.test")
    monkeypatch.setattr(worker_settings, "smtp_from_name", "DiffMind Tests")
    monkeypatch.setattr(worker_settings, "smtp_starttls", False)
    monkeypatch.setattr(worker_settings, "smtp_ssl", False)
    monkeypatch.setattr(worker_settings, "smtp_timeout_seconds", 5.0)
    async with server:
        yield state
    server.close()
    await server.wait_closed()
