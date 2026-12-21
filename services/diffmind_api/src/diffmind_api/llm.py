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
