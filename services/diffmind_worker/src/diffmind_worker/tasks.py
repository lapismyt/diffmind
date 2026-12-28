import asyncio
import hashlib
import html
import logging
import re
import time
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage as MIMEMessage
from email.utils import formataddr
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiosmtplib
import httpx
from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError
from diffmind_core.db import (
    Change,
    ChangeEmbedding,
    EmailMessage,
    NotificationDigest,
    Snapshot,
    TrackedPage,
    User,
)
from diffmind_core.embeddings import (
    EmbeddingClient,
    EmbeddingConfig,
    EmbeddingError,
    change_embedding_text,
)
from diffmind_core.llm import LLMClient, LLMConfig, LLMError, summarize_change
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from diffmind_worker import metrics
from diffmind_worker.broker import broker
from diffmind_worker.db import async_session_maker
from diffmind_worker.lock import redis_lock
from diffmind_worker.notification_policy import (
    quiet_hours_defer_until,
    resolve_timezone,
)
from diffmind_worker.settings import settings
from diffmind_worker.webhook import decrypt_webhook_secret, post_webhook

logger = logging.getLogger(__name__)


def _format_expires_at(expires_at: Any, timezone: Any = None) -> str:
    """Format an ISO timestamp for humans, in the recipient's timezone if known."""
    if expires_at is None or expires_at == "":
        return ""
    try:
        expires = datetime.fromisoformat(str(expires_at))
    except TypeError, ValueError:
        return str(expires_at)
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)

    zone = UTC
    zone_label = "UTC"
    if isinstance(timezone, str) and timezone.strip():
        candidate = timezone.strip()
        try:
            zone = ZoneInfo(candidate)
            zone_label = candidate
        except ZoneInfoNotFoundError, ValueError, OSError:
            pass

    local = expires.astimezone(zone)
    formatted = local.strftime("%d %B %Y, %H:%M")
    if zone is UTC:
        return f"{formatted} UTC"
    return f"{formatted} ({zone_label})"


def _llm_client() -> LLMClient:
    return LLMClient(
        LLMConfig(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            proxy_url=settings.llm_proxy_url,
        )
    )


def _embedding_client() -> EmbeddingClient:
    return EmbeddingClient(
        EmbeddingConfig(
            base_url=settings.embedding_base_url or settings.llm_base_url,
            api_key=settings.embedding_api_key or settings.llm_api_key,
            model=settings.embedding_model,
            proxy_url=settings.embedding_proxy_url or settings.llm_proxy_url,
        )
    )


def embedding_configured() -> bool:
    return _embedding_client().configured


async def _fetch_page(
    *,
    url: str,
    selector: str | None,
    ignore_patterns: list[str],
    previous_content: str | None,
    wait_for_selector: str | None = None,
    wait_after_load_ms: int = 0,
    scroll_page: bool = False,
) -> dict[str, Any]:
    payload = {
        "url": url,
        "selector": selector,
        "ignore_patterns": ignore_patterns,
        "previous_content": previous_content,
        "wait_for_selector": wait_for_selector,
        "wait_after_load_ms": wait_after_load_ms,
        "scroll_page": scroll_page,
    }
    timeout = httpx.Timeout(90.0, connect=10.0)
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        response = await client.post(
            settings.scraper_url.rstrip("/") + "/check", json=payload
        )
        if response.status_code >= 400:
            detail = response.text[:500]
            raise RuntimeError(
                f"Scraper returned HTTP {response.status_code}: {detail}"
            )
        data = response.json()

    required = {"content", "content_hash", "changed", "title"}
    if not required.issubset(data):
        raise RuntimeError("Scraper returned an unexpected response")
    return data


def _retry_delay_seconds(failures: int, interval_seconds: int) -> int:
    exponent = min(max(failures - 1, 0), 10)
    return min(settings.page_retry_base_seconds * (2**exponent), interval_seconds)


async def _mark_error(page_id: int, error: str) -> None:
    now = datetime.now(UTC)
    async with async_session_maker() as session, session.begin():
        result = await session.execute(
            select(TrackedPage).where(TrackedPage.id == page_id).with_for_update()
        )
        page = result.scalar_one_or_none()
        if page is None:
            return
        failures = (page.consecutive_failures or 0) + 1
        retry_delay = _retry_delay_seconds(failures, page.interval_seconds)
        page.consecutive_failures = failures
        page.last_checked_at = now
        page.last_status = "error"
        page.last_error = error[:2000]
        page.next_check_at = now + timedelta(seconds=retry_delay)
    metrics.PAGE_CHECKS.labels(status="error").inc()
    logger.warning(
        "Page %s check failed (attempt %s), retry in %ss: %s",
        page_id,
        failures,
        retry_delay,
        error[:300],
    )


async def _run_check(page_id: int) -> None:
    async with async_session_maker() as session:
        page_result = await session.execute(
            select(TrackedPage).where(TrackedPage.id == page_id)
        )
        page = page_result.scalar_one_or_none()
        if page is None or not page.is_active:
            return
        url = page.url
        selector = page.selector
        ignore_patterns = list(page.ignore_patterns or [])
        wait_for_selector = page.wait_for_selector
        wait_after_load_ms = page.wait_after_load_ms
        scroll_page = bool(page.scroll_page)
        interval_seconds = page.interval_seconds
        snapshot_result = await session.execute(
            select(Snapshot)
            .where(Snapshot.page_id == page_id)
            .order_by(Snapshot.fetched_at.desc(), Snapshot.id.desc())
            .limit(1)
        )
        previous = snapshot_result.scalar_one_or_none()
        previous_id = previous.id if previous is not None else None
        previous_content = previous.content if previous is not None else None
        previous_hash = previous.content_hash if previous is not None else None

    try:
        fetched = await _fetch_page(
            url=url,
            selector=selector,
            ignore_patterns=ignore_patterns,
            previous_content=previous_content,
            wait_for_selector=wait_for_selector,
            wait_after_load_ms=wait_after_load_ms,
            scroll_page=scroll_page,
        )
    except Exception as exc:  # noqa: BLE001 - scraper/network failures are recorded on the page
        await _mark_error(page_id, str(exc))
        return

    now = datetime.now(UTC)
    new_content = str(fetched["content"])
    new_hash = str(fetched["content_hash"])
    new_title = fetched.get("title")
    changed = previous_id is not None and (
        bool(fetched["changed"]) or new_hash != previous_hash
    )
    change_id: int | None = None

    async with async_session_maker() as session, session.begin():
        page_result = await session.execute(
            select(TrackedPage).where(TrackedPage.id == page_id).with_for_update()
        )
        page = page_result.scalar_one_or_none()
        if page is None:
            return

        latest_result = await session.execute(
            select(Snapshot.id)
            .where(Snapshot.page_id == page_id)
            .order_by(Snapshot.fetched_at.desc(), Snapshot.id.desc())
            .limit(1)
        )
        latest_id = latest_result.scalar_one_or_none()
        if latest_id != previous_id:
            # Another worker advanced the page while this task was scraping. Drop
            # the stale result instead of storing a duplicate snapshot/change.
            logger.info(
                "Skipping stale result for page %s (expected snapshot %s, found %s)",
                page_id,
                previous_id,
                latest_id,
            )
            return

        page.last_checked_at = now
        page.last_status = "ok"
        page.last_error = None
        page.consecutive_failures = 0
        page.next_check_at = now + timedelta(seconds=interval_seconds)
        if isinstance(new_title, str) and new_title.strip():
            page.title = new_title.strip()[:512]

        if page.baseline_reset_pending:
            # Comparison settings changed: store the current content as the new
            # baseline without reporting a diff against the old extraction.
            page.baseline_reset_pending = False
            session.add(
                Snapshot(
                    page_id=page_id,
                    content=new_content,
                    content_hash=new_hash,
                    fetched_at=now,
                )
            )
        elif previous_id is None:
            session.add(
                Snapshot(
                    page_id=page_id,
                    content=new_content,
                    content_hash=new_hash,
                    fetched_at=now,
                )
            )
        elif changed:
            snapshot = Snapshot(
                page_id=page_id,
                content=new_content,
                content_hash=new_hash,
                fetched_at=now,
            )
            session.add(snapshot)
            await session.flush()
            diff = str(fetched.get("diff") or "")
            statement = (
                pg_insert(Change)
                .values(
                    page_id=page_id,
                    old_snapshot_id=previous_id,
                    new_snapshot_id=snapshot.id,
                    diff=diff,
                    created_at=now,
                    notification_next_attempt_at=now,
                )
                .on_conflict_do_nothing(
                    index_elements=[Change.page_id, Change.new_snapshot_id]
                )
                .returning(Change.id)
            )
            result = await session.execute(statement)
            change_id = result.scalar_one_or_none()

    metrics.PAGE_CHECKS.labels(status="ok").inc()
    logger.info("Checked page %s: changed=%s change_id=%s", page_id, changed, change_id)
    if change_id is None:
        return

    metrics.CHANGES_CREATED.inc()
    await _summarize_change(change_id)


@broker.task(queue_name="checks")
async def check_page(page_id: int) -> None:
    async with redis_lock(
        f"diffmind:lock:page:{page_id}", settings.page_lock_ttl_seconds
    ) as acquired:
        if not acquired:
            logger.info("Page %s is already being checked, skipping duplicate", page_id)
            return
        started = time.perf_counter()
        try:
            await _run_check(page_id)
        finally:
            metrics.PAGE_CHECK_DURATION.observe(time.perf_counter() - started)


async def _summarize_change(change_id: int) -> None:
    client = _llm_client()
    if not client.configured:
        return

    async with async_session_maker() as session:
        result = await session.execute(
            select(Change, TrackedPage)
            .join(TrackedPage, TrackedPage.id == Change.page_id)
            .where(Change.id == change_id)
        )
        row = result.first()
        if row is None:
            return
        change, page = row
        page_title, page_url, diff = (
            page.display_name or page.title,
            page.url,
            change.diff,
        )

    started = time.perf_counter()
    try:
        summary = await summarize_change(
            client, page_title=page_title, url=page_url, diff=diff
        )
    except LLMError as exc:
        metrics.LLM_REQUESTS.labels(operation="summary", status="error").inc()
        logger.warning("Failed to summarize change %s: %s", change_id, exc)
        return
    finally:
        metrics.LLM_DURATION.labels(operation="summary").observe(
            time.perf_counter() - started
        )
    metrics.LLM_REQUESTS.labels(operation="summary", status="ok").inc()

    async with async_session_maker() as session, session.begin():
        result = await session.execute(select(Change).where(Change.id == change_id))
        change = result.scalar_one_or_none()
        if change is not None:
            change.summary = summary
            # The embedding is built from summary + diff, so mark it for refresh.
            change.embedding_attempts = 0
            change.embedding_error = None
            change.embedding_next_attempt_at = datetime.now(UTC)


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n...[truncated]"


def _notification_text(
    *,
    title: str,
    page_url: str,
    page_id: int,
    summary: str | None,
    diff: str,
) -> str:
    subject = html.escape(title)
    link = html.escape(page_url, quote=True)
    details = (
        html.escape(summary)
        if summary
        else f"<pre>{html.escape(_truncate(diff, 1500))}</pre>"
    )
    details_url = f"{settings.frontend_url.rstrip('/')}/pages/{page_id}"
    text = (
        f"<b>Page changed:</b> {subject}\n"
        f"{link}\n\n"
        f"{details}\n\n"
        f'<a href="{html.escape(details_url, quote=True)}">Open change history</a>'
    )
    if len(text) > 4096:
        text = text[:4050] + "\n...[truncated]"
    return text


REGEX_ALERT_TIMEOUT_SECONDS = 1.0


def _run_alert_regex(pattern: str, haystack: str) -> bool:
    try:
        return re.search(pattern, haystack) is not None
    except re.error:
        return True


async def _alert_matches(
    alert_condition: dict[str, Any] | None, diff: str, summary: str | None
) -> bool:
    if not alert_condition:
        return True
    mode = alert_condition.get("mode")
    value = alert_condition.get("value")
    if not isinstance(mode, str) or not isinstance(value, str) or not value:
        return True
    haystack = f"{summary or ''}\n{diff}"
    if len(haystack) > 20_000:
        haystack = haystack[:20_000]
    if mode == "contains":
        return value.lower() in haystack.lower()
    if mode == "not_contains":
        return value.lower() not in haystack.lower()
    if mode == "regex":
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(_run_alert_regex, value, haystack),
                timeout=REGEX_ALERT_TIMEOUT_SECONDS,
            )
        except TimeoutError:
            logger.warning("Alert regex timed out; treating as matched")
            return True
    return True


def _header_safe(value: str) -> str:
    cleaned = " ".join(value.replace("\r", " ").replace("\n", " ").split())
    return cleaned[:200]


def _change_email(
    *,
    recipient: str,
    title: str,
    page_url: str,
    page_id: int,
    summary: str | None,
    diff: str,
) -> MIMEMessage:
    details_url = f"{settings.frontend_url.rstrip('/')}/pages/{page_id}"
    snippet = summary if summary else _truncate(diff, 1500)
    text = (
        f"Page changed: {title}\n"
        f"{page_url}\n\n"
        f"{snippet}\n\n"
        f"Open change history: {details_url}"
    )
    html_body = (
        f"<h2>Page changed</h2>"
        f'<p><a href="{html.escape(page_url, quote=True)}">'
        f"{html.escape(title)}</a></p>"
        f"<pre>{html.escape(snippet)}</pre>"
        f'<p><a href="{html.escape(details_url, quote=True)}">'
        "Open change history</a></p>"
    )
    message = MIMEMessage()
    from_name = settings.smtp_from_name or "DiffMind"
    message["From"] = formataddr((from_name, settings.smtp_from_email or ""))
    message["To"] = recipient
    message["Subject"] = f"Page changed: {_header_safe(title)}"
    message.set_content(text)
    message.add_alternative(html_body, subtype="html")
    return message


def _digest_email(
    *, recipient: str, kind: str, period_date: date, messages: list[str]
) -> MIMEMessage:
    label = "Daily digest" if kind == "daily" else "Weekly digest"
    subject = f"DiffMind {label.lower()} — {period_date.isoformat()}"
    combined_html = "\n".join(f"<div>{message}</div>" for message in messages)
    plain = html.unescape(re.sub(r"<[^>]+>", "\n", combined_html))
    message = MIMEMessage()
    from_name = settings.smtp_from_name or "DiffMind"
    message["From"] = formataddr((from_name, settings.smtp_from_email or ""))
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(plain)
    message.add_alternative(combined_html, subtype="html")
    return message


async def _deliver_change_email(
    *,
    recipient: str,
    title: str,
    page_url: str,
    page_id: int,
    summary: str | None,
    diff: str,
) -> None:
    if not settings.smtp_host or not settings.smtp_from_email:
        raise RuntimeError("SMTP_HOST and SMTP_FROM_EMAIL are not configured")
    await _deliver_email(
        _change_email(
            recipient=recipient,
            title=title,
            page_url=page_url,
            page_id=page_id,
            summary=summary,
            diff=diff,
        )
    )


async def _deliver_digest_email(
    *, recipient: str, kind: str, period_date: date, messages: list[str]
) -> None:
    if not settings.smtp_host or not settings.smtp_from_email:
        raise RuntimeError("SMTP_HOST and SMTP_FROM_EMAIL are not configured")
    await _deliver_email(
        _digest_email(
            recipient=recipient,
            kind=kind,
            period_date=period_date,
            messages=messages,
        )
    )


async def _mark_notification_sent(change_id: int, error: str | None = None) -> None:
    async with async_session_maker() as session, session.begin():
        result = await session.execute(select(Change).where(Change.id == change_id))
        change = result.scalar_one_or_none()
        if change is not None:
            change.notified_at = datetime.now(UTC)
            change.notification_error = error
            change.notification_next_attempt_at = None
    metrics.NOTIFICATIONS.labels(status="sent").inc()


async def _defer_notification(change_id: int, until: datetime) -> None:
    async with async_session_maker() as session, session.begin():
        result = await session.execute(select(Change).where(Change.id == change_id))
        change = result.scalar_one_or_none()
        if change is not None and change.notified_at is None:
            change.notification_next_attempt_at = until
    metrics.NOTIFICATIONS.labels(status="deferred").inc()


async def _mark_notification_filtered(change_id: int, reason: str) -> None:
    async with async_session_maker() as session, session.begin():
        change = await session.get(Change, change_id)
        if change is not None and change.notified_at is None:
            change.notified_at = datetime.now(UTC)
            change.notification_error = None
            change.notification_next_attempt_at = None
    metrics.NOTIFICATIONS.labels(status="filtered").inc()
    logger.info("Notification for change %s filtered: %s", change_id, reason)


async def _mark_notification_failed(
    change_id: int, error: str, fatal: bool = False
) -> None:
    now = datetime.now(UTC)
    async with async_session_maker() as session, session.begin():
        result = await session.execute(select(Change).where(Change.id == change_id))
        change = result.scalar_one_or_none()
        if change is None:
            return
        attempts = (change.notification_attempts or 0) + 1
        change.notification_attempts = attempts
        change.notification_error = error[:2000]
        if fatal or attempts >= settings.notification_max_attempts:
            change.notified_at = now
            change.notification_next_attempt_at = None
            metrics.NOTIFICATIONS.labels(status="failed").inc()
        else:
            delay = settings.notification_retry_base_seconds * (
                2 ** min(attempts - 1, 10)
            )
            change.notification_next_attempt_at = now + timedelta(seconds=delay)
            metrics.NOTIFICATIONS.labels(status="retry").inc()


async def _mark_embedding_failed(change_id: int, error: str) -> None:
    now = datetime.now(UTC)
    async with async_session_maker() as session, session.begin():
        result = await session.execute(
            select(Change).where(Change.id == change_id).with_for_update()
        )
        change = result.scalar_one_or_none()
        if change is None:
            return
        change.embedding_attempts += 1
        change.embedding_error = error[:2000]
        if change.embedding_attempts >= settings.embedding_max_attempts:
            change.embedding_next_attempt_at = None
        else:
            delay = settings.embedding_retry_base_seconds * (
                2 ** (change.embedding_attempts - 1)
            )
            change.embedding_next_attempt_at = now + timedelta(seconds=delay)
    metrics.EMBEDDINGS.labels(status="error").inc()
    logger.warning("Embedding failed for change %s: %s", change_id, error)


@broker.task(queue_name="embeddings")
async def embed_change(change_id: int) -> None:
    client = _embedding_client()
    if not client.configured:
        return
    model = client.config.model or ""

    async with async_session_maker() as session, session.begin():
        result = await session.execute(
            select(Change).where(Change.id == change_id).with_for_update()
        )
        change = result.scalar_one_or_none()
        if change is None:
            return
        if change.embedding_attempts >= settings.embedding_max_attempts:
            return
        text = change_embedding_text(
            change.diff,
            change.summary,
            max_chars=settings.embedding_max_input_chars,
        )
        content_hash = hashlib.sha256(text.encode()).hexdigest()
        existing = await session.get(ChangeEmbedding, change_id)
        if (
            existing is not None
            and existing.model == model
            and existing.content_hash == content_hash
        ):
            change.embedding_attempts = 0
            change.embedding_error = None
            change.embedding_next_attempt_at = None
            return

    started = time.perf_counter()
    try:
        vectors = await client.embed([text])
    except EmbeddingError as exc:
        await _mark_embedding_failed(change_id, str(exc))
        return
    finally:
        metrics.EMBEDDING_DURATION.observe(time.perf_counter() - started)

    async with async_session_maker() as session, session.begin():
        result = await session.execute(
            select(Change).where(Change.id == change_id).with_for_update()
        )
        change = result.scalar_one_or_none()
        if change is None:
            return
        statement = (
            pg_insert(ChangeEmbedding)
            .values(
                change_id=change_id,
                embedding=vectors[0],
                model=model,
                content_hash=content_hash,
            )
            .on_conflict_do_update(
                index_elements=[ChangeEmbedding.change_id],
                set_={
                    "embedding": vectors[0],
                    "model": model,
                    "content_hash": content_hash,
                    "created_at": func.now(),
                },
            )
        )
        await session.execute(statement)
        change.embedding_attempts = 0
        change.embedding_error = None
        change.embedding_next_attempt_at = None
    metrics.EMBEDDINGS.labels(status="ok").inc()
    logger.info("Embedded change %s", change_id)


@broker.task(queue_name="notifications")
async def send_notification(change_id: int) -> None:
    async with redis_lock(
        f"diffmind:lock:notification:{change_id}",
        settings.notification_retry_base_seconds,
    ) as acquired:
        if not acquired:
            return

        async with async_session_maker() as session:
            result = await session.execute(
                select(Change, TrackedPage, User)
                .join(TrackedPage, TrackedPage.id == Change.page_id)
                .join(User, User.id == TrackedPage.user_id)
                .where(Change.id == change_id)
            )
            row = result.first()
            if row is None:
                return
            change, page, user = row
            if change.notified_at is not None:
                return
            user_id = user.id
            tg_id = user.tg_id
            email_address = user.email
            email_verified = user.email_verified_at is not None
            email_enabled = bool(user.email_notifications_enabled)
            webhook_url = user.webhook_url
            webhook_secret = user.webhook_secret or ""
            title = page.display_name or page.title or page.url
            page_url = page.url
            page_id = page.id
            notify_enabled = bool(page.notify_enabled)
            alert_condition = page.alert_condition
            summary = change.summary
            diff = change.diff
            change_created_at = change.created_at
            notification_mode = user.notification_mode or "instant"
            timezone = user.timezone
            quiet_hours_start = user.quiet_hours_start
            quiet_hours_end = user.quiet_hours_end

        if notification_mode != "instant":
            logger.debug(
                "Skipping instant notification for change %s in %s mode",
                change_id,
                notification_mode,
            )
            return

        if not notify_enabled:
            logger.debug(
                "Skipping instant notification for change %s on muted page",
                change_id,
            )
            return

        if not await _alert_matches(alert_condition, diff, summary):
            await _mark_notification_filtered(
                change_id, "alert condition was not matched"
            )
            return

        has_email = email_enabled and email_verified
        has_webhook = bool(webhook_url)
        has_telegram = tg_id is not None
        if not has_telegram and not has_email and not has_webhook:
            await _mark_notification_failed(
                change_id, "Telegram account is not linked", fatal=True
            )
            return
        if (
            has_telegram
            and not settings.telegram_bot_token
            and not has_email
            and not has_webhook
        ):
            await _mark_notification_failed(
                change_id, "TELEGRAM_BOT_TOKEN is not configured", fatal=True
            )
            return

        defer_until = quiet_hours_defer_until(
            now=datetime.now(UTC),
            timezone=timezone,
            start=quiet_hours_start,
            end=quiet_hours_end,
        )
        if defer_until is not None:
            logger.info(
                "Deferring notification for change %s until %s (quiet hours)",
                change_id,
                defer_until.isoformat(),
            )
            await _defer_notification(change_id, defer_until)
            return

        delivered = 0
        errors: list[str] = []
        fatal = False

        if has_telegram:
            if not settings.telegram_bot_token:
                errors.append("TELEGRAM_BOT_TOKEN is not configured")
            else:
                text = _notification_text(
                    title=title,
                    page_url=page_url,
                    page_id=page_id,
                    summary=summary,
                    diff=diff,
                )
                bot = Bot(token=settings.telegram_bot_token)
                try:
                    await bot.send_message(
                        chat_id=tg_id,
                        text=text,
                        disable_web_page_preview=True,
                        parse_mode="HTML",
                    )
                    delivered += 1
                except TelegramForbiddenError as exc:
                    async with async_session_maker() as session, session.begin():
                        result = await session.execute(
                            select(User).where(User.id == user_id)
                        )
                        user = result.scalar_one_or_none()
                        if user is not None:
                            user.tg_id = None
                    if not has_email and not has_webhook:
                        errors.append(f"Telegram forbidden, account unlinked: {exc}")
                        fatal = True
                    else:
                        logger.warning(
                            "Telegram forbidden for change %s; unlinked and "
                            "continuing with other channels",
                            change_id,
                        )
                except Exception as exc:  # noqa: BLE001 - transient Telegram/network failures are retried
                    logger.warning(
                        "Failed to send Telegram notification for change %s: %s",
                        change_id,
                        exc,
                    )
                    errors.append(f"Telegram: {exc}")
                finally:
                    await bot.session.close()

        if has_email:
            try:
                await _deliver_change_email(
                    recipient=email_address,
                    title=title,
                    page_url=page_url,
                    page_id=page_id,
                    summary=summary,
                    diff=diff,
                )
                delivered += 1
            except Exception as exc:  # noqa: BLE001 - SMTP/network errors are retried
                logger.warning(
                    "Failed to send email notification for change %s: %s",
                    change_id,
                    exc,
                )
                errors.append(f"Email: {exc}")

        if has_webhook:
            payload = {
                "event": "change.detected",
                "change_id": change_id,
                "page_id": page_id,
                "page_title": title,
                "page_url": page_url,
                "summary": summary,
                "diff": _truncate(diff, 5000),
                "created_at": (
                    change_created_at.isoformat() if change_created_at else None
                ),
            }
            try:
                await post_webhook(
                    webhook_url or "",
                    payload,
                    decrypt_webhook_secret(webhook_secret),
                    allow_private=settings.webhook_allow_private_networks,
                    timeout_seconds=settings.webhook_timeout_seconds,
                )
                delivered += 1
            except Exception as exc:  # noqa: BLE001 - webhook/network failures are retried
                logger.warning(
                    "Failed to deliver webhook notification for change %s: %s",
                    change_id,
                    exc,
                )
                errors.append(f"Webhook: {exc}")

        if errors:
            await _mark_notification_failed(change_id, "; ".join(errors), fatal=fatal)
            return
        await _mark_notification_sent(change_id)


MAX_DIGEST_CHANGES_PER_PAGE = 5
MAX_DIGEST_SNIPPET = 240
MAX_DIGEST_MESSAGE = 4000


def _format_digest_time(created_at: datetime, timezone: str | None) -> str:
    local = created_at.astimezone(resolve_timezone(timezone))
    return local.strftime("%d %b %H:%M")


def _digest_messages(
    *,
    kind: str,
    period_date: date,
    rows: list[tuple[Change, TrackedPage]],
    timezone: str | None,
) -> list[str]:
    groups: dict[int, tuple[TrackedPage, list[Change]]] = {}
    for change, page in rows:
        if page.id not in groups:
            groups[page.id] = (page, [])
        groups[page.id][1].append(change)

    kind_title = "Daily digest" if kind == "daily" else "Weekly digest"
    blocks = [f"<b>DiffMind — {kind_title}</b> ({period_date.isoformat()})"]
    for page, changes in groups.values():
        detail_url = f"{settings.frontend_url.rstrip('/')}/pages/{page.id}"
        safe_title = html.escape(page.display_name or page.title or page.url)
        safe_url = html.escape(detail_url, quote=True)
        blocks.append(
            f'\n<b>{safe_title}</b>\n<a href="{safe_url}">Open change history</a>'
        )
        for change in changes[:MAX_DIGEST_CHANGES_PER_PAGE]:
            summary = change.summary or change.diff
            snippet = " ".join(summary.split())
            snippet = _truncate(snippet, MAX_DIGEST_SNIPPET)
            blocks.append(
                f"• {html.escape(_format_digest_time(change.created_at, timezone))}"
                f" — {html.escape(snippet)}"
            )
        remaining = len(changes) - MAX_DIGEST_CHANGES_PER_PAGE
        if remaining > 0:
            blocks.append(
                f"… and {remaining} more changes — open the history link above."
            )

    chunks: list[str] = []
    current = ""
    for block in blocks:
        candidate = block if not current else f"{current}\n{block}"
        if current and len(candidate) > MAX_DIGEST_MESSAGE:
            chunks.append(current)
            current = block
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


async def _mark_digest_empty(digest_id: int) -> None:
    async with async_session_maker() as session, session.begin():
        digest = await session.get(NotificationDigest, digest_id, with_for_update=True)
        if digest is None or digest.status != "pending":
            return
        digest.status = "empty"
        digest.next_attempt_at = None
    metrics.DIGESTS.labels(status="empty").inc()


async def _mark_digest_sent(digest_id: int, change_ids: list[int]) -> None:
    now = datetime.now(UTC)
    async with async_session_maker() as session, session.begin():
        digest = await session.get(NotificationDigest, digest_id, with_for_update=True)
        if digest is None or digest.status != "pending":
            return
        if change_ids:
            await session.execute(
                update(Change)
                .where(
                    Change.id.in_(change_ids),
                    Change.notified_at.is_(None),
                )
                .values(
                    notified_at=now,
                    notification_error=None,
                    notification_next_attempt_at=None,
                )
            )
        digest.status = "sent"
        digest.sent_at = now
        digest.next_attempt_at = None
        digest.last_error = None
    metrics.DIGESTS.labels(status="sent").inc()


async def _mark_digest_failed(digest_id: int, error: str, fatal: bool = False) -> None:
    now = datetime.now(UTC)
    async with async_session_maker() as session, session.begin():
        digest = await session.get(NotificationDigest, digest_id, with_for_update=True)
        if digest is None or digest.status != "pending":
            return
        attempts = (digest.attempts or 0) + 1
        digest.attempts = attempts
        digest.last_error = error[:2000]
        if fatal or attempts >= settings.notification_max_attempts:
            digest.status = "failed"
            digest.next_attempt_at = None
            outcome = "failed"
        else:
            delay = settings.notification_retry_base_seconds * (
                2 ** min(attempts - 1, 10)
            )
            digest.next_attempt_at = now + timedelta(seconds=delay)
            outcome = "retry"
    metrics.DIGESTS.labels(status=outcome).inc()


@broker.task(queue_name="notifications")
async def send_digest(digest_id: int) -> None:
    async with redis_lock(
        f"diffmind:lock:digest:{digest_id}",
        settings.notification_retry_base_seconds,
    ) as acquired:
        if not acquired:
            return

        async with async_session_maker() as session:
            digest = await session.get(NotificationDigest, digest_id)
            if digest is None or digest.status != "pending":
                return
            user = await session.get(User, digest.user_id)
            if user is None:
                return
            user_id = user.id
            tg_id = user.tg_id
            email_address = user.email
            email_verified = user.email_verified_at is not None
            email_enabled = bool(user.email_notifications_enabled)
            webhook_url = user.webhook_url
            webhook_secret = user.webhook_secret or ""
            timezone = user.timezone
            kind = digest.kind
            period_date = digest.period_date
            change_ids = list(digest.change_ids or [])

        has_email = email_enabled and email_verified
        has_webhook = bool(webhook_url)
        has_telegram = tg_id is not None
        if not has_telegram and not has_email and not has_webhook:
            await _mark_digest_failed(
                digest_id, "Telegram account is not linked", fatal=True
            )
            return
        if (
            has_telegram
            and not settings.telegram_bot_token
            and not has_email
            and not has_webhook
        ):
            await _mark_digest_failed(
                digest_id, "TELEGRAM_BOT_TOKEN is not configured", fatal=True
            )
            return

        if not change_ids:
            await _mark_digest_empty(digest_id)
            return

        async with async_session_maker() as session:
            result = await session.execute(
                select(Change, TrackedPage)
                .join(TrackedPage, TrackedPage.id == Change.page_id)
                .where(
                    Change.id.in_(change_ids),
                    Change.notified_at.is_(None),
                    TrackedPage.user_id == user_id,
                    TrackedPage.notify_enabled.is_(True),
                )
                .order_by(Change.created_at.asc(), Change.id.asc())
            )
            all_rows = list(result.all())

        rows = []
        for change, page in all_rows:
            if await _alert_matches(page.alert_condition, change.diff, change.summary):
                rows.append((change, page))
        if not rows:
            await _mark_digest_empty(digest_id)
            return

        messages = _digest_messages(
            kind=kind,
            period_date=period_date,
            rows=[(change, page) for change, page in rows],
            timezone=timezone,
        )
        delivered = 0
        errors: list[str] = []
        fatal = False

        if has_telegram:
            if not settings.telegram_bot_token:
                errors.append("TELEGRAM_BOT_TOKEN is not configured")
            else:
                bot = Bot(token=settings.telegram_bot_token)
                try:
                    for message in messages:
                        await bot.send_message(
                            chat_id=tg_id,
                            text=message,
                            disable_web_page_preview=True,
                            parse_mode="HTML",
                        )
                    delivered += 1
                except TelegramForbiddenError as exc:
                    async with async_session_maker() as session, session.begin():
                        result = await session.execute(
                            select(User).where(User.id == user_id)
                        )
                        user = result.scalar_one_or_none()
                        if user is not None:
                            user.tg_id = None
                    if not has_email and not has_webhook:
                        errors.append(f"Telegram forbidden, account unlinked: {exc}")
                        fatal = True
                    else:
                        logger.warning(
                            "Telegram forbidden for digest %s; unlinked and "
                            "continuing with other channels",
                            digest_id,
                        )
                except Exception as exc:  # noqa: BLE001 - transient Telegram/network failures are retried
                    logger.warning(
                        "Failed to send Telegram digest %s: %s", digest_id, exc
                    )
                    errors.append(f"Telegram: {exc}")
                finally:
                    await bot.session.close()

        if has_email:
            try:
                await _deliver_digest_email(
                    recipient=email_address,
                    kind=kind,
                    period_date=period_date,
                    messages=messages,
                )
                delivered += 1
            except Exception as exc:  # noqa: BLE001 - SMTP/network errors are retried
                logger.warning("Failed to send email digest %s: %s", digest_id, exc)
                errors.append(f"Email: {exc}")

        if has_webhook:
            payload = {
                "event": "notification.digest",
                "digest_id": digest_id,
                "kind": kind,
                "period_date": period_date.isoformat(),
                "changes": [
                    {
                        "change_id": change.id,
                        "page_id": page.id,
                        "page_title": page.display_name or page.title or page.url,
                        "page_url": page.url,
                        "summary": change.summary,
                        "diff": _truncate(change.diff, 3000),
                        "created_at": (
                            change.created_at.isoformat() if change.created_at else None
                        ),
                    }
                    for change, page in rows
                ],
            }
            try:
                await post_webhook(
                    webhook_url or "",
                    payload,
                    decrypt_webhook_secret(webhook_secret),
                    allow_private=settings.webhook_allow_private_networks,
                    timeout_seconds=settings.webhook_timeout_seconds,
                )
                delivered += 1
            except Exception as exc:  # noqa: BLE001 - webhook/network failures are retried
                logger.warning(
                    "Failed to deliver webhook digest %s: %s", digest_id, exc
                )
                errors.append(f"Webhook: {exc}")

        if errors:
            await _mark_digest_failed(digest_id, "; ".join(errors), fatal=fatal)
            return
        await _mark_digest_sent(digest_id, [change.id for change, _ in rows])


def _build_email(
    *,
    recipient: str,
    subject: str,
    heading: str,
    intro: str,
    action_label: str,
    action_url: str,
    expiry_note: str,
    footer: str,
) -> MIMEMessage:
    text = f"{heading}\n\n{intro}\n{action_url}\n{expiry_note}\n\n{footer}"
    html_body = (
        f"<h2>{html.escape(heading)}</h2>"
        f"<p>{html.escape(intro)}</p>"
        f'<p><a href="{html.escape(action_url, quote=True)}">'
        f"{html.escape(action_label)}</a></p>"
        f'<p class="muted">{html.escape(expiry_note.strip())}</p>'
        f"<p>{html.escape(footer)}</p>"
    )
    message = MIMEMessage()
    from_name = settings.smtp_from_name or "DiffMind"
    message["From"] = formataddr((from_name, settings.smtp_from_email or ""))
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(text)
    message.add_alternative(html_body, subtype="html")
    return message


def _verification_email(
    *, recipient: str, token: str, expires_at: str | None, timezone: str | None = None
) -> MIMEMessage:
    verify_url = (
        f"{settings.frontend_url.rstrip('/')}/verify-email"
        f"?token={quote(token, safe='')}"
    )
    formatted_expiry = _format_expires_at(expires_at, timezone)
    expiry_note = (
        f"This link expires on {formatted_expiry}." if formatted_expiry else ""
    )
    return _build_email(
        recipient=recipient,
        subject="Verify your DiffMind email",
        heading="Confirm your DiffMind email address",
        intro="Open this link to verify your account:",
        action_label="Verify email",
        action_url=verify_url,
        expiry_note=expiry_note,
        footer="If you did not create a DiffMind account, you can ignore this email.",
    )


def _password_reset_email(
    *, recipient: str, token: str, expires_at: str | None, timezone: str | None = None
) -> MIMEMessage:
    reset_url = (
        f"{settings.frontend_url.rstrip('/')}/reset-password"
        f"?token={quote(token, safe='')}"
    )
    formatted_expiry = _format_expires_at(expires_at, timezone)
    expiry_note = (
        f"This link expires on {formatted_expiry}." if formatted_expiry else ""
    )
    return _build_email(
        recipient=recipient,
        subject="Reset your DiffMind password",
        heading="Reset your DiffMind password",
        intro="Open this link to choose a new password:",
        action_label="Reset password",
        action_url=reset_url,
        expiry_note=expiry_note,
        footer="If you did not request a password reset, you can ignore this email.",
    )


async def _deliver_email(message: MIMEMessage) -> None:
    if not settings.smtp_host or not settings.smtp_from_email:
        raise RuntimeError("SMTP_HOST and SMTP_FROM_EMAIL are not configured")
    await aiosmtplib.send(
        message,
        hostname=settings.smtp_host,
        port=settings.smtp_port,
        username=settings.smtp_username or None,
        password=settings.smtp_password or None,
        start_tls=settings.smtp_starttls,
        use_tls=settings.smtp_ssl,
        timeout=settings.smtp_timeout_seconds,
    )


async def _mark_email_sent(email_id: int) -> None:
    async with async_session_maker() as session, session.begin():
        message = await session.get(EmailMessage, email_id)
        if message is None:
            return
        message.sent_at = datetime.now(UTC)
        message.last_error = None
        message.next_attempt_at = datetime.now(UTC)
        message.payload = {}
        kind = message.kind
    metrics.EMAILS.labels(kind=kind, status="sent").inc()


async def _cancel_email(email_id: int, reason: str) -> None:
    async with async_session_maker() as session, session.begin():
        message = await session.get(EmailMessage, email_id)
        if message is None:
            return
        now = datetime.now(UTC)
        message.cancelled_at = now
        message.last_error = reason[:2000]
        message.payload = {}


async def _mark_email_failed(email_id: int, error: str, *, fatal: bool = False) -> None:
    now = datetime.now(UTC)
    async with async_session_maker() as session, session.begin():
        message = await session.get(EmailMessage, email_id)
        if message is None:
            return
        attempts = (message.attempts or 0) + 1
        message.attempts = attempts
        message.last_error = error[:2000]
        kind = message.kind
        if fatal or attempts >= settings.email_max_attempts:
            message.failed_at = now
            message.next_attempt_at = now
            message.payload = {}
            outcome = "failed"
        else:
            delay = settings.email_retry_base_seconds * 2 ** min(attempts - 1, 10)
            message.next_attempt_at = now + timedelta(seconds=delay)
            outcome = "retry"
    metrics.EMAILS.labels(kind=kind, status=outcome).inc()
    logger.warning(
        "Failed to deliver email %s (attempt %s): %s", email_id, attempts, error[:300]
    )


@broker.task(queue_name="emails")
async def send_email(email_id: int) -> None:
    async with redis_lock(
        f"diffmind:lock:email:{email_id}",
        settings.email_lock_ttl_seconds,
    ) as acquired:
        if not acquired:
            return

        async with async_session_maker() as session:
            message = await session.get(EmailMessage, email_id)
            if message is None:
                return
            if (
                message.sent_at is not None
                or message.failed_at is not None
                or message.cancelled_at is not None
            ):
                return
            user = await session.get(User, message.user_id)
            if user is None:
                await _cancel_email(email_id, "User no longer exists")
                return
            recipient = message.recipient
            kind = message.kind
            payload = dict(message.payload or {})
            if kind == "email_verification" and user.email_verified_at is not None:
                await _cancel_email(email_id, "Email is already verified")
                return

        token = payload.get("token")
        if kind not in ("email_verification", "password_reset") or not token:
            await _mark_email_failed(
                email_id, "Email payload is incomplete", fatal=True
            )
            return

        if kind == "password_reset":
            delivery = _password_reset_email(
                recipient=recipient,
                token=str(token),
                expires_at=payload.get("expires_at"),
                timezone=payload.get("timezone"),
            )
        else:
            delivery = _verification_email(
                recipient=recipient,
                token=str(token),
                expires_at=payload.get("expires_at"),
                timezone=payload.get("timezone"),
            )
        try:
            await _deliver_email(delivery)
        except Exception as exc:  # noqa: BLE001 - SMTP/network errors are retried
            await _mark_email_failed(email_id, str(exc))
            return

        await _mark_email_sent(email_id)
