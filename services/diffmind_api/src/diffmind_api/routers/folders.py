from diffmind_core.db import Folder, TrackedPage, User
from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from diffmind_api.db import DbSessionDep
from diffmind_api.models import (
    MAX_FOLDERS_PER_USER,
    FolderCreate,
    FolderOut,
    FolderUpdate,
)
from diffmind_api.security import CurrentUserDep

router = APIRouter(prefix="/folders", tags=["folders"])


async def _lock_user(db_session: AsyncSession, user_id: int) -> None:
    await db_session.execute(
        select(User.id).where(User.id == user_id).with_for_update()
    )


async def _get_owned_folder(
    db_session: AsyncSession, user_id: int, folder_id: int
) -> Folder:
    result = await db_session.execute(
        select(Folder).where(Folder.id == folder_id, Folder.user_id == user_id)
    )
    folder = result.scalar_one_or_none()
    if folder is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Folder not found"
        )
    return folder


async def _ensure_unique_name(
    db_session: AsyncSession,
    user_id: int,
    name: str,
    exclude_folder_id: int | None = None,
) -> None:
    query = select(Folder.id).where(
        Folder.user_id == user_id, func.lower(Folder.name) == name.lower()
    )
    if exclude_folder_id is not None:
        query = query.where(Folder.id != exclude_folder_id)
    existing = (await db_session.execute(query)).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"You already have a folder named '{name}'",
        )


async def _page_count(db_session: AsyncSession, folder_id: int) -> int:
    result = await db_session.execute(
        select(func.count())
        .select_from(TrackedPage)
        .where(TrackedPage.folder_id == folder_id)
    )
    return int(result.scalar_one())


def _folder_out(folder: Folder, page_count: int = 0) -> FolderOut:
    return FolderOut(id=folder.id, name=folder.name, page_count=page_count)


@router.get("", response_model=list[FolderOut])
async def list_folders(
    user: CurrentUserDep, db_session: DbSessionDep
) -> list[FolderOut]:
    result = await db_session.execute(
        select(Folder, func.count(TrackedPage.id))
        .outerjoin(TrackedPage, TrackedPage.folder_id == Folder.id)
        .where(Folder.user_id == user.id)
        .group_by(Folder.id)
        .order_by(func.lower(Folder.name), Folder.id)
    )
    return [_folder_out(folder, int(count)) for folder, count in result.all()]


@router.post("", status_code=status.HTTP_201_CREATED, response_model=FolderOut)
async def create_folder(
    req: FolderCreate, user: CurrentUserDep, db_session: DbSessionDep
) -> FolderOut:
    await _lock_user(db_session, user.id)
    count_result = await db_session.execute(
        select(func.count()).select_from(Folder).where(Folder.user_id == user.id)
    )
    if int(count_result.scalar_one()) >= MAX_FOLDERS_PER_USER:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Folder limit reached ({MAX_FOLDERS_PER_USER} folders). "
                "Delete an unused folder before creating a new one."
            ),
        )
    await _ensure_unique_name(db_session, user.id, req.name)
    folder = Folder(user_id=user.id, name=req.name)
    db_session.add(folder)
    await db_session.flush()
    await db_session.refresh(folder)
    await db_session.commit()
    return _folder_out(folder)


@router.patch("/{folder_id}", response_model=FolderOut)
async def update_folder(
    folder_id: int,
    req: FolderUpdate,
    user: CurrentUserDep,
    db_session: DbSessionDep,
) -> FolderOut:
    await _lock_user(db_session, user.id)
    folder = await _get_owned_folder(db_session, user.id, folder_id)
    if "name" in req.model_fields_set and req.name is not None:
        await _ensure_unique_name(
            db_session, user.id, req.name, exclude_folder_id=folder.id
        )
        folder.name = req.name
    await db_session.flush()
    await db_session.refresh(folder)
    page_count = await _page_count(db_session, folder.id)
    await db_session.commit()
    return _folder_out(folder, page_count)


@router.delete("/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_folder(
    folder_id: int, user: CurrentUserDep, db_session: DbSessionDep
) -> Response:
    await _lock_user(db_session, user.id)
    folder = await _get_owned_folder(db_session, user.id, folder_id)
    await db_session.delete(folder)
    await db_session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
