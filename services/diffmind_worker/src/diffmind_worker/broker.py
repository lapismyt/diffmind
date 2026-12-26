from diffmind_core.logging import configure_logging
from taskiq import TaskiqEvents
from taskiq_aio_pika import AioPikaBroker, Queue

from diffmind_worker.db import async_engine
from diffmind_worker.lock import close_redis
from diffmind_worker.metrics import start_metrics_server
from diffmind_worker.settings import settings

broker = AioPikaBroker(
    url=settings.rabbitmq_url,
    task_queues=[
        Queue(name="checks"),
        Queue(name="notifications"),
        Queue(name="emails"),
        Queue(name="embeddings"),
    ],
    dead_letter_queue=Queue(name="taskiq.dead_letter"),
)


@broker.on_event(TaskiqEvents.WORKER_STARTUP)
async def _on_worker_startup(_state) -> None:
    configure_logging("worker", settings.log_level, settings.log_format)
    if settings.metrics_enabled:
        start_metrics_server(settings.worker_metrics_port, settings.metrics_token)


@broker.on_event(TaskiqEvents.WORKER_SHUTDOWN)
async def _on_worker_shutdown(_state) -> None:
    await close_redis()
    await async_engine.dispose()
