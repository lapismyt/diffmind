import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text

from diffmind_worker import metrics
from diffmind_worker.db import async_session_maker
from diffmind_worker.settings import settings

logger = logging.getLogger(__name__)

_DELETE_EXPIRED_CHANGES = text(
    """
    DELETE FROM changes
    WHERE id IN (
        SELECT id FROM changes
        WHERE created_at < :cutoff
        ORDER BY created_at
        LIMIT :batch
    )
    RETURNING id
    """
)

_DELETE_EXCESS_CHANGES = text(
    """
    DELETE FROM changes
    WHERE id IN (
        SELECT id FROM (
            SELECT id,
                   row_number() OVER (
                       PARTITION BY page_id
                       ORDER BY created_at DESC, id DESC
                   ) AS rn
            FROM changes
        ) ranked
        WHERE rn > :max_per_page
        LIMIT :batch
    )
    RETURNING id
    """
)

_DELETE_ORPHAN_SNAPSHOTS = text(
    """
    DELETE FROM snapshots
    WHERE id IN (
        SELECT s.id FROM snapshots s
        WHERE NOT EXISTS (
            SELECT 1 FROM changes c
            WHERE c.old_snapshot_id = s.id OR c.new_snapshot_id = s.id
        )
        AND s.id <> (
            SELECT latest.id FROM snapshots latest
            WHERE latest.page_id = s.page_id
            ORDER BY latest.fetched_at DESC, latest.id DESC
            LIMIT 1
        )
        LIMIT :batch
    )
    RETURNING id
    """
)


async def _delete_in_batches(statement: Any, params: dict[str, Any], kind: str) -> int:
    batch = max(1, settings.retention_batch_size)
    total = 0
    async with async_session_maker() as session:
        while True:
            result = await session.execute(statement, {**params, "batch": batch})
            deleted = len(result.scalars().all())
            await session.commit()
            if deleted == 0:
                break
            total += deleted
            if deleted < batch:
                break
    if total:
        metrics.RETENTION_DELETED.labels(kind=kind).inc(total)
    return total


async def run_retention(now: datetime | None = None) -> tuple[int, int]:
    """Prune old changes and snapshots that are no longer referenced.

    Snapshots are deleted only after the changes referencing them, and the latest
    snapshot of every page is always kept as the comparison baseline.
    """
    if not settings.retention_enabled:
        return 0, 0
    now = now or datetime.now(UTC)
    cutoff = now - timedelta(days=settings.retention_days)

    changes_deleted = await _delete_in_batches(
        _DELETE_EXPIRED_CHANGES, {"cutoff": cutoff}, "changes"
    )
    if settings.retention_max_changes_per_page > 0:
        changes_deleted += await _delete_in_batches(
            _DELETE_EXCESS_CHANGES,
            {"max_per_page": settings.retention_max_changes_per_page},
            "changes",
        )
    snapshots_deleted = await _delete_in_batches(
        _DELETE_ORPHAN_SNAPSHOTS, {}, "snapshots"
    )

    if changes_deleted or snapshots_deleted:
        logger.info(
            "Retention deleted %s changes and %s snapshots",
            changes_deleted,
            snapshots_deleted,
        )
    return changes_deleted, snapshots_deleted
