from dataclasses import dataclass

import httpx

MAX_DIFF_FOR_SUMMARY = 12_000
MAX_CONTEXT_CHARS = 28_000
MAX_CHANGES_FOR_QA = 12


class LLMError(RuntimeError):
    """Raised when the LLM provider request fails."""


@dataclass(frozen=True)
class LLMConfig:
    base_url: str | None = None
    api_key: str | None = None
    model: str | None = None
    proxy_url: str | None = None

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.api_key and self.model)


class LLMClient:
    def __init__(self, config: LLMConfig, timeout: float = 60.0) -> None:
        self.config = config
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return self.config.configured

    async def complete(
        self,
        system: str,
        user: str,
        *,
        temperature: float = 0.2,
        max_tokens: int = 700,
    ) -> str:
        base_url = self.config.base_url
        api_key = self.config.api_key
        model = self.config.model
        if not (base_url and api_key and model):
            raise LLMError("LLM is not configured")

        url = base_url.rstrip("/") + "/chat/completions"
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        headers = {"Authorization": f"Bearer {api_key}"}

        try:
            async with httpx.AsyncClient(
                timeout=self.timeout,
                trust_env=False,
                proxy=self.config.proxy_url or None,
            ) as client:
                response = await client.post(url, json=payload, headers=headers)
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise LLMError(f"LLM request failed: {exc}") from exc

        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("Unexpected LLM response format") from exc

        if not isinstance(content, str) or not content.strip():
            raise LLMError("LLM returned an empty response")
        return str(content).strip()


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n...[truncated]"


async def summarize_change(
    client: LLMClient,
    *,
    page_title: str | None,
    url: str,
    diff: str,
) -> str:
    system = (
        "You summarize web page changes for short Telegram notifications. "
        "Write 2-4 concise sentences describing what actually changed. "
        "Ignore formatting, whitespace, ads and navigation noise. "
        "Do not invent facts that are not present in the diff. Reply in English."
    )
    user = (
        f"Page: {page_title or url}\nURL: {url}\n\n"
        f"Diff:\n{_truncate(diff, MAX_DIFF_FOR_SUMMARY)}"
    )
    return await client.complete(system, user)


async def answer_question(
    client: LLMClient,
    *,
    page_title: str | None,
    url: str,
    changes: list[tuple[str, str, str | None]],
    question: str,
) -> str:
    """Answer a question using a list of (created_at, diff, summary) tuples."""
    system = (
        "You are an assistant that answers questions about changes of a tracked web "
        "page. Use only the supplied change history. If the answer is not in the "
        "history, say so. Be concise but specific, mention dates when useful. "
        "Reply in English."
    )

    history_parts: list[str] = []
    used = 0
    for created_at, diff, summary in changes:
        block = f"### Change at {created_at}\n"
        if summary:
            block += f"Summary: {summary}\n"
        block += f"Diff:\n{_truncate(diff, 4000)}\n"
        if used + len(block) > MAX_CONTEXT_CHARS:
            break
        history_parts.append(block)
        used += len(block)

    history = "\n".join(history_parts) if history_parts else "(no changes recorded yet)"
    user = (
        f"Page: {page_title or url}\nURL: {url}\n\n"
        f"Change history (newest first):\n{history}\n\n"
        f"Question: {question}"
    )
    return await client.complete(system, user, temperature=0.1, max_tokens=900)


async def answer_question_across_pages(
    client: LLMClient,
    *,
    changes: list[tuple[str | None, str, str, str, str | None]],
    question: str,
) -> str:
    """Answer a question using changes from several tracked pages.

    Each tuple is (page_title, url, created_at, diff, summary).
    """
    system = (
        "You are an assistant that answers questions about changes of tracked web "
        "pages. Use only the supplied change history. If the answer is not in the "
        "history, say so. Be concise but specific, mention page names and dates "
        "when useful. Reply in English."
    )

    history_parts: list[str] = []
    used = 0
    for page_title, url, created_at, diff, summary in changes:
        block = f"### Page: {page_title or url}\nURL: {url}\n"
        block += f"Changed at: {created_at}\n"
        if summary:
            block += f"Summary: {summary}\n"
        block += f"Diff:\n{_truncate(diff, 4000)}\n"
        if used + len(block) > MAX_CONTEXT_CHARS:
            break
        history_parts.append(block)
        used += len(block)

    history = "\n".join(history_parts) if history_parts else "(no changes recorded yet)"
    user = (
        f"Change history across tracked pages (newest first):\n{history}\n\n"
        f"Question: {question}"
    )
    return await client.complete(system, user, temperature=0.1, max_tokens=900)
