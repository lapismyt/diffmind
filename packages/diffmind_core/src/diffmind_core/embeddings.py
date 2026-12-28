from dataclasses import dataclass

import httpx

MAX_EMBEDDING_INPUT_CHARS = 8000
EMBEDDING_DIMENSIONS = 1536


class EmbeddingError(RuntimeError):
    """Raised when the embedding provider request fails."""


@dataclass(frozen=True)
class EmbeddingConfig:
    base_url: str | None = None
    api_key: str | None = None
    model: str | None = None
    proxy_url: str | None = None

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.api_key and self.model)


class EmbeddingClient:
    def __init__(self, config: EmbeddingConfig, timeout: float = 60.0) -> None:
        self.config = config
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return self.config.configured

    async def embed(self, texts: list[str]) -> list[list[float]]:
        base_url = self.config.base_url
        api_key = self.config.api_key
        model = self.config.model
        if not (base_url and api_key and model):
            raise EmbeddingError("Embeddings are not configured")
        if not texts:
            return []

        url = base_url.rstrip("/") + "/embeddings"
        payload = {"model": model, "input": texts}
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
            raise EmbeddingError(f"Embedding request failed: {exc}") from exc

        try:
            entries = sorted(data["data"], key=lambda item: item.get("index", 0))
            vectors = [
                [float(value) for value in entry["embedding"]] for entry in entries
            ]
        except (KeyError, TypeError, ValueError) as exc:
            raise EmbeddingError("Unexpected embedding response format") from exc

        if len(vectors) != len(texts):
            raise EmbeddingError(
                f"Embedding provider returned {len(vectors)} vectors for "
                f"{len(texts)} inputs"
            )
        dimensions = {len(vector) for vector in vectors}
        if len(dimensions) != 1 or 0 in dimensions:
            raise EmbeddingError("Embedding provider returned inconsistent dimensions")
        if dimensions != {EMBEDDING_DIMENSIONS}:
            raise EmbeddingError(
                f"Embedding provider returned {dimensions.pop()} dimensions; "
                f"DiffMind expects {EMBEDDING_DIMENSIONS}"
            )
        return vectors


def change_embedding_text(
    diff: str,
    summary: str | None,
    *,
    max_chars: int = MAX_EMBEDDING_INPUT_CHARS,
) -> str:
    text = diff
    if summary:
        text = f"Summary: {summary}\n\nDiff:\n{diff}" if diff else f"Summary: {summary}"
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + "\n...[truncated]"
