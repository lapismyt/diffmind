import logging
from html.parser import HTMLParser
from typing import cast
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException, status
from pydantic import HttpUrl, TypeAdapter, ValidationError

from diffmind_api.settings import settings

logger = logging.getLogger(__name__)

MAX_PREVIEW_CHARS = 5000
MAX_IMPORT_URLS = 500

_http_url_adapter = TypeAdapter(HttpUrl)


class _BookmarkHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "a":
            return
        for name, value in attrs:
            if name.lower() == "href" and value:
                self.hrefs.append(value)
                break


def extract_bookmark_urls(bookmarks_html: str) -> list[str]:
    parser = _BookmarkHTMLParser()
    parser.feed(bookmarks_html)
    parser.close()
    return parser.hrefs


def normalize_import_url(value: str) -> str | None:
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        parsed = urlsplit(cleaned)
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    try:
        validated = _http_url_adapter.validate_python(cleaned)
    except ValidationError:
        return None
    return str(validated)


def collect_import_urls(urls: list[str], bookmarks_html: str | None) -> list[str]:
    candidates = list(urls)
    if bookmarks_html:
        candidates.extend(extract_bookmark_urls(bookmarks_html))
    collected: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        normalized = normalize_import_url(candidate)
        if normalized is None or normalized in seen:
            continue
        seen.add(normalized)
        collected.append(normalized)
        if len(collected) >= MAX_IMPORT_URLS:
            break
    return collected


_PREVIEW_ERROR_MESSAGES: dict[str, tuple[int, str]] = {
    "invalid_url": (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "The URL is not valid or cannot be loaded",
    ),
    "blocked_url": (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "The URL is not valid or cannot be loaded",
    ),
    "blocked_request": (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "The URL is not valid or cannot be loaded",
    ),
    "blocked_redirect": (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "The URL is not valid or cannot be loaded",
    ),
    "dns_resolution_failed": (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "The URL is not valid or cannot be loaded",
    ),
    "invalid_ignore_pattern": (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "One or more ignore patterns are not valid regular expressions",
    ),
    "invalid_wait": (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "Wait after load must be between 0 and 15000 ms",
    ),
    "selector_not_found": (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "The CSS selector was not found on the page",
    ),
    "extraction_failed": (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "Could not extract content from the page with the selected settings",
    ),
    "empty_content_after_ignore": (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "Page content is empty after applying ignore patterns",
    ),
    "timeout": (
        status.HTTP_504_GATEWAY_TIMEOUT,
        "Preview timed out while rendering the page",
    ),
}


def _preview_error(code: str, scraper_status: int) -> tuple[int, str]:
    mapped = _PREVIEW_ERROR_MESSAGES.get(code)
    if mapped is not None:
        return mapped
    if scraper_status in (400, 403, 422):
        return (
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Could not preview this page with the selected settings",
        )
    return (
        status.HTTP_502_BAD_GATEWAY,
        "Could not preview this page right now, try again later",
    )


async def fetch_page_preview(
    *,
    url: str,
    selector: str | None,
    ignore_patterns: list[str],
    wait_for_selector: str | None,
    wait_after_load_ms: int,
    scroll_page: bool,
) -> dict[str, object]:
    payload = {
        "url": url,
        "selector": selector,
        "ignore_patterns": ignore_patterns,
        "previous_content": None,
        "wait_for_selector": wait_for_selector,
        "wait_after_load_ms": wait_after_load_ms,
        "scroll_page": scroll_page,
    }
    timeout = httpx.Timeout(90.0, connect=10.0)
    try:
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            response = await client.post(
                settings.scraper_url.rstrip("/") + "/check", json=payload
            )
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Preview timed out while rendering the page",
        ) from exc
    except httpx.HTTPError as exc:
        logger.warning("Preview scraper request failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Scraper is unavailable, try again later",
        ) from exc

    if response.status_code >= 400:
        code = ""
        raw_message = ""
        try:
            data = response.json()
            error = data.get("error") if isinstance(data, dict) else None
            if isinstance(error, dict):
                if isinstance(error.get("code"), str):
                    code = error["code"]
                if isinstance(error.get("message"), str):
                    raw_message = error["message"]
        except ValueError:
            pass
        logger.warning(
            "Preview scraper rejected request: status=%s code=%s message=%s",
            response.status_code,
            code or "unknown",
            raw_message[:300],
        )
        http_status, message = _preview_error(code, response.status_code)
        raise HTTPException(status_code=http_status, detail=message)

    try:
        data = response.json()
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Scraper returned an unexpected response",
        ) from exc
    if not isinstance(data, dict) or "content" not in data:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Scraper returned an unexpected response",
        )
    return cast("dict[str, object]", data)
