from diffmind_core.db import PageTag, Tag, User
from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from diffmind_api.db import DbSessionDep
from diffmind_api.models import TagCreate, TagOut, TagUpdate
from diffmind_api.security import CurrentUserDep

router = APIRouter(prefix="/tags", tags=["tags"])

MAX_TAGS_PER_USER = 20


async def _lock_user(db_session: AsyncSession, user_id: int) -> None:
    await db_session.execute(
        select(User.id).where(User.id == user_id).with_for_update()
    )


async def _get_owned_tag(db_session: AsyncSession, user_id: int, tag_id: int) -> Tag:
    result = await db_session.execute(
        select(Tag).where(Tag.id == tag_id, Tag.user_id == user_id)
    )
    tag = result.scalar_one_or_none()
    if tag is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Tag not found"
        )
    return tag


async def _ensure_unique_name(
    db_session: AsyncSession,
    user_id: int,
    name: str,
    exclude_tag_id: int | None = None,
) -> None:
    query = select(Tag.id).where(
        Tag.user_id == user_id, func.lower(Tag.name) == name.lower()
    )
    if exclude_tag_id is not None:
        query = query.where(Tag.id != exclude_tag_id)
    existing = (await db_session.execute(query)).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"You already have a tag named '{name}'",
        )


async def _page_count(db_session: AsyncSession, tag_id: int) -> int:
    result = await db_session.execute(
        select(func.count()).select_from(PageTag).where(PageTag.tag_id == tag_id)
    )
    return int(result.scalar_one())


def _tag_out(tag: Tag, page_count: int = 0) -> TagOut:
    return TagOut(id=tag.id, name=tag.name, color=tag.color, page_count=page_count)


@router.get("", response_model=list[TagOut])
async def list_tags(user: CurrentUserDep, db_session: DbSessionDep) -> list[TagOut]:
    result = await db_session.execute(
        select(Tag, func.count(PageTag.page_id))
        .outerjoin(PageTag, PageTag.tag_id == Tag.id)
        .where(Tag.user_id == user.id)
        .group_by(Tag.id)
        .order_by(func.lower(Tag.name), Tag.id)
    )
    return [_tag_out(tag, int(count)) for tag, count in result.all()]


@router.post("", status_code=status.HTTP_201_CREATED, response_model=TagOut)
async def create_tag(
    req: TagCreate, user: CurrentUserDep, db_session: DbSessionDep
) -> TagOut:
    await _lock_user(db_session, user.id)
    count_result = await db_session.execute(
        select(func.count()).select_from(Tag).where(Tag.user_id == user.id)
    )
    if int(count_result.scalar_one()) >= MAX_TAGS_PER_USER:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Tag limit reached ({MAX_TAGS_PER_USER} tags). "
                "Delete an unused tag before creating a new one."
            ),
        )
    await _ensure_unique_name(db_session, user.id, req.name)
    tag = Tag(user_id=user.id, name=req.name, color=req.color)
    db_session.add(tag)
    await db_session.flush()
    await db_session.refresh(tag)
    await db_session.commit()
    return _tag_out(tag)


@router.patch("/{tag_id}", response_model=TagOut)
async def update_tag(
    tag_id: int,
    req: TagUpdate,
    user: CurrentUserDep,
    db_session: DbSessionDep,
) -> TagOut:
    await _lock_user(db_session, user.id)
    tag = await _get_owned_tag(db_session, user.id, tag_id)
    if "name" in req.model_fields_set and req.name is not None:
        await _ensure_unique_name(db_session, user.id, req.name, exclude_tag_id=tag.id)
        tag.name = req.name
    if "color" in req.model_fields_set and req.color is not None:
        tag.color = req.color
    await db_session.flush()
    await db_session.refresh(tag)
    page_count = await _page_count(db_session, tag.id)
    await db_session.commit()
    return _tag_out(tag, page_count)


@router.delete("/{tag_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_tag(
    tag_id: int, user: CurrentUserDep, db_session: DbSessionDep
) -> Response:
    await _lock_user(db_session, user.id)
    tag = await _get_owned_tag(db_session, user.id, tag_id)
    await db_session.delete(tag)
    await db_session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
