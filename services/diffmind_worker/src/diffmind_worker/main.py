"""Worker entrypoint module.

Tasks are discovered by taskiq from ``diffmind_worker.tasks``; this module
exists so ``python -m diffmind_worker.main`` is not needed in deployment.
"""

from diffmind_worker import tasks
from diffmind_worker.broker import broker


def main() -> None:
    print(  # noqa: T201
        "Run the worker with: taskiq worker diffmind_worker.broker:broker "
        "diffmind_worker.tasks"
    )


__all__ = ["broker", "main", "tasks"]
