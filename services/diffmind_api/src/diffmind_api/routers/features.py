from fastapi import APIRouter

from diffmind_api.llm import get_embedding_client, get_llm_client
from diffmind_api.models import FeaturesOut
from diffmind_api.settings import settings

router = APIRouter(tags=["features"])


@router.get("/features", response_model=FeaturesOut)
async def get_features() -> FeaturesOut:
    return FeaturesOut(
        telegram_enabled=settings.telegram_enabled,
        ai_enabled=get_llm_client().configured,
        password_reset_enabled=settings.password_reset_enabled,
        semantic_search_enabled=get_embedding_client().configured,
    )
