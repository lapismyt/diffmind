from diffmind_core.embeddings import EmbeddingClient, EmbeddingConfig
from diffmind_core.llm import LLMClient, LLMConfig

from diffmind_api import settings


def get_llm_client() -> LLMClient:
    return LLMClient(
        LLMConfig(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            proxy_url=settings.llm_proxy_url,
        )
    )


def get_embedding_client() -> EmbeddingClient:
    return EmbeddingClient(
        EmbeddingConfig(
            base_url=settings.embedding_base_url or settings.llm_base_url,
            api_key=settings.embedding_api_key or settings.llm_api_key,
            model=settings.embedding_model,
            proxy_url=settings.embedding_proxy_url or settings.llm_proxy_url,
        )
    )
