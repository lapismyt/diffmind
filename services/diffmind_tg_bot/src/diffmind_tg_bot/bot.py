import asyncio
import contextlib
import html
import logging

import httpx
from aiogram import Bot, Dispatcher, Router
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import Message

from diffmind_tg_bot.settings import settings

logger = logging.getLogger(__name__)
router = Router(name="diffmind")

MAX_MESSAGE_LEN = 4000


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=settings.api_url.rstrip("/"),
        headers={"X-Internal-Token": settings.internal_token},
        timeout=httpx.Timeout(90.0, connect=10.0),
        trust_env=False,
    )


def _split(text: str) -> list[str]:
    chunks: list[str] = []
    while len(text) > MAX_MESSAGE_LEN:
        cut = text.rfind("\n", 0, MAX_MESSAGE_LEN)
        if cut < MAX_MESSAGE_LEN // 2:
            cut = MAX_MESSAGE_LEN
        chunks.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        chunks.append(text)
    return chunks


async def _reply_long(message: Message, text: str) -> None:
    for chunk in _split(text):
        await message.answer(chunk, parse_mode=ParseMode.HTML)


@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject) -> None:
    code = (command.args or "").strip()
    if not code:
        await message.answer(
            "Hi! I send notifications about tracked web page changes.\n\n"
            "To link your account, open the profile page in the DiffMind web app "
            'and press "Link Telegram", then follow the deep link.'
        )
        return
    if message.from_user is None:
        return

    try:
        async with _client() as client:
            response = await client.post(
                "/internal/telegram/link",
                json={"code": code, "tg_id": message.from_user.id},
            )
    except httpx.HTTPError:
        await message.answer("The DiffMind API is unavailable, please try again later.")
        return

    if response.status_code == 200:
        await message.answer(
            "Your Telegram account is linked. Use /pages to see tracked pages, "
            "/settings for notification preferences, /mute &lt;page_id&gt; and "
            "/unmute &lt;page_id&gt; to toggle page notifications, "
            "/last &lt;page_id&gt; for the latest change and "
            "/ask &lt;page_id&gt; &lt;question&gt; to ask AI about the history.",
            parse_mode=ParseMode.HTML,
        )
    elif response.status_code == 404:
        await message.answer(
            "This link is invalid or has expired. Request a new link in the web app."
        )
    else:
        logger.warning(
            "Telegram link failed: %s %s", response.status_code, response.text[:300]
        )
        await message.answer("Could not link the account, please try again later.")


@router.message(Command("pages"))
async def cmd_pages(message: Message) -> None:
    if message.from_user is None:
        return
    try:
        async with _client() as client:
            response = await client.get(
                f"/internal/telegram/{message.from_user.id}/pages"
            )
    except httpx.HTTPError:
        await message.answer("The DiffMind API is unavailable, please try again later.")
        return

    if response.status_code == 404:
        await message.answer(
            "Your Telegram account is not linked yet. Link it in the web app."
        )
        return
    if response.status_code != 200:
        await message.answer("Could not load pages right now.")
        return

    pages = response.json()
    if not pages:
        await message.answer("You have no tracked pages yet.")
        return

    lines = ["<b>Tracked pages</b>"]
    for page in pages:
        title = html.escape(
            page.get("display_name") or page.get("title") or page["url"]
        )
        url = html.escape(page["url"], quote=True)
        status = html.escape(page.get("last_status") or "pending")
        last_change = page.get("last_change_at")
        line = f'• <b>#{page["id"]}</b> <a href="{url}">{title}</a> — {status}'
        if page.get("notify_enabled") is False:
            line += ", muted"
        if last_change:
            line += f", last change: {html.escape(last_change)}"
        lines.append(line)
    await _reply_long(message, "\n".join(lines))


WEEKDAYS = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]


@router.message(Command("settings"))
async def cmd_settings(message: Message) -> None:
    if message.from_user is None:
        return
    try:
        async with _client() as client:
            response = await client.get(
                f"/internal/telegram/{message.from_user.id}/settings"
            )
    except httpx.HTTPError:
        await message.answer("The DiffMind API is unavailable, please try again later.")
        return

    if response.status_code == 404:
        await message.answer(
            "Your Telegram account is not linked yet. Link it in the web app."
        )
        return
    if response.status_code != 200:
        await message.answer("Could not load notification settings right now.")
        return

    data = response.json()
    mode = data.get("mode", "instant")
    labels = {
        "instant": "Instant",
        "daily_digest": "Daily digest",
        "weekly_digest": "Weekly digest",
    }
    lines = [
        "<b>Notification settings</b>",
        f"Mode: {html.escape(labels.get(mode, mode))}",
    ]
    if mode != "instant":
        hour = int(data.get("digest_hour", 9))
        lines.append(f"Digest time: {hour:02d}:00")
    if mode == "weekly_digest":
        weekday = int(data.get("digest_weekday", 0))
        weekday_name = WEEKDAYS[weekday] if 0 <= weekday <= 6 else str(weekday)
        lines.append(f"Digest day: {weekday_name}")
    quiet_start = data.get("quiet_hours_start")
    quiet_end = data.get("quiet_hours_end")
    if quiet_start and quiet_end:
        lines.append(f"Quiet hours: {quiet_start}–{quiet_end}")
    else:
        lines.append("Quiet hours: off")
    lines.append(f"Time zone: {html.escape(str(data.get('timezone') or 'UTC'))}")
    settings_url = html.escape(
        f"{settings.frontend_url.rstrip('/')}/settings", quote=True
    )
    lines.append(f'<a href="{settings_url}">Change these settings in the web app</a>')
    await _reply_long(message, "\n".join(lines))


async def _toggle_page_notifications(
    message: Message, page_id: int, enabled: bool
) -> None:
    if message.from_user is None:
        return
    try:
        async with _client() as client:
            response = await client.patch(
                f"/internal/telegram/{message.from_user.id}/pages/{page_id}/notifications",
                json={"notify_enabled": enabled},
            )
    except httpx.HTTPError:
        await message.answer("The DiffMind API is unavailable, please try again later.")
        return

    if response.status_code == 404:
        await message.answer("Your account is not linked or the page was not found.")
        return
    if response.status_code != 200:
        await message.answer("Could not update page notifications right now.")
        return

    page = response.json()
    title = html.escape(
        page.get("display_name")
        or page.get("title")
        or page.get("url")
        or f"#{page_id}"
    )
    if enabled:
        await message.answer(
            f"Notifications enabled for <b>#{page_id}</b> {title}.",
            parse_mode=ParseMode.HTML,
        )
    else:
        await message.answer(
            f"Notifications muted for <b>#{page_id}</b> {title}. "
            "Use /unmute &lt;page_id&gt; to re-enable.",
            parse_mode=ParseMode.HTML,
        )


@router.message(Command("mute"))
async def cmd_mute(message: Message, command: CommandObject) -> None:
    raw = (command.args or "").strip()
    if not raw.isdigit():
        await message.answer("Usage: /mute &lt;page_id&gt;", parse_mode=ParseMode.HTML)
        return
    await _toggle_page_notifications(message, int(raw), False)


@router.message(Command("unmute"))
async def cmd_unmute(message: Message, command: CommandObject) -> None:
    raw = (command.args or "").strip()
    if not raw.isdigit():
        await message.answer(
            "Usage: /unmute &lt;page_id&gt;", parse_mode=ParseMode.HTML
        )
        return
    await _toggle_page_notifications(message, int(raw), True)


@router.message(Command("last"))
async def cmd_last(message: Message, command: CommandObject) -> None:
    if message.from_user is None:
        return
    raw = (command.args or "").strip()
    if not raw.isdigit():
        await message.answer("Usage: /last &lt;page_id&gt;", parse_mode=ParseMode.HTML)
        return
    page_id = int(raw)
    try:
        async with _client() as client:
            response = await client.get(
                f"/internal/telegram/{message.from_user.id}/pages/{page_id}/last-change"
            )
    except httpx.HTTPError:
        await message.answer("The DiffMind API is unavailable, please try again later.")
        return

    if response.status_code == 404:
        await message.answer("Page not found or it has no changes yet.")
        return
    if response.status_code != 200:
        await message.answer("Could not load the latest change right now.")
        return

    change = response.json()
    text = f"<b>Latest change</b> ({html.escape(change['created_at'])})\n\n"
    if change.get("summary"):
        text += html.escape(change["summary"])
    else:
        text += f"<pre>{html.escape(change['diff'][:3000])}</pre>"
    await _reply_long(message, text)


@router.message(Command("ask"))
async def cmd_ask(message: Message, command: CommandObject) -> None:
    if message.from_user is None:
        return
    raw = (command.args or "").strip()
    parts = raw.split(maxsplit=1)
    if len(parts) < 2 or not parts[0].isdigit():
        await message.answer(
            "Usage: /ask &lt;page_id&gt; &lt;question&gt;", parse_mode=ParseMode.HTML
        )
        return
    page_id = int(parts[0])
    question = parts[1].strip()

    try:
        async with _client() as client:
            response = await client.post(
                f"/internal/telegram/{message.from_user.id}/ask",
                json={"page_id": page_id, "question": question},
            )
    except httpx.HTTPError:
        await message.answer("The DiffMind API is unavailable, please try again later.")
        return

    if response.status_code == 404:
        await message.answer("Your account is not linked or the page was not found.")
        return
    if response.status_code == 503:
        await message.answer("AI features are not configured on this server.")
        return
    if response.status_code != 200:
        detail = "Could not get an answer right now."
        with contextlib.suppress(ValueError):
            detail = response.json().get("detail", detail)
        await message.answer(html.escape(str(detail)))
        return

    answer = response.json().get("answer", "")
    await _reply_long(message, html.escape(answer))


async def run_bot() -> None:
    if not settings.telegram_bot_token:
        logger.error(
            "TELEGRAM_BOT_TOKEN is not configured; bot is idle until restarted "
            "with a token"
        )
        await asyncio.Event().wait()
        return
    bot = Bot(token=settings.telegram_bot_token)
    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    logger.info("Starting DiffMind Telegram bot")
    await dispatcher.start_polling(bot)


def main() -> None:
    import asyncio

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    asyncio.run(run_bot())
