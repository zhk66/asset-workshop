from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user, hash_password, require_roles
from app.models.auth import User, UserRole
from app.schemas.api import UserCreateRequest, UserOut, UserUpdateRequest

router = APIRouter(prefix="/users", tags=["users"])

DEFAULT_GROUPS = ["运营一组", "运营二组", "运营三组"]


@router.get("/groups")
async def list_groups(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[str]:
    res = await db.execute(
        select(User.group_name).where(User.team_id == current_user.team_id).distinct()
    )
    existing = [r[0] for r in res.all() if r[0] and r[0] != "运营主管"]
    merged = list(dict.fromkeys(DEFAULT_GROUPS + existing))
    return merged


@router.get("", response_model=list[UserOut])
async def list_users(
    group_name: str | None = Query(default=None),
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> list[UserOut]:
    stmt = select(User).where(User.team_id == current_user.team_id)
    if current_user.role == UserRole.OPERATOR.value:
        # Strict group isolation: operators only see members in their own group (no cross-group dispatch!)
        stmt = stmt.where(User.group_name == current_user.group_name)
    elif group_name and group_name.strip():
        stmt = stmt.where(User.group_name == group_name.strip())
    res = await db.execute(stmt.order_by(User.id.asc()))
    return [UserOut.model_validate(u) for u in res.scalars().all()]


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: UserCreateRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> UserOut:
    exists = await db.execute(select(User).where(User.username == payload.username))
    if exists.scalar_one_or_none() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="用户名已存在")

    user = User(
        team_id=current_user.team_id,
        username=payload.username,
        display_name=payload.display_name,
        password_hash=hash_password(payload.password),
        role=payload.role,
        group_name=payload.group_name.strip() or "运营一组",
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return UserOut.model_validate(user)


@router.patch("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: int,
    payload: UserUpdateRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> UserOut:
    res = await db.execute(
        select(User).where(User.id == user_id, User.team_id == current_user.team_id)
    )
    user = res.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")

    if user.id == current_user.id:
        if payload.is_active is False:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="禁止停用当前登录的主管账号")
        if payload.role is not None and payload.role != UserRole.ADMIN.value:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="禁止降权当前登录的主管账号")

    if payload.display_name is not None:
        user.display_name = payload.display_name
    if payload.role is not None:
        user.role = payload.role
    if payload.group_name is not None:
        user.group_name = payload.group_name.strip() or "运营一组"
    if payload.ai_daily_quota_limit is not None:
        user.ai_daily_quota_limit = payload.ai_daily_quota_limit
    if payload.is_active is not None:
        user.is_active = payload.is_active

    await db.commit()
    await db.refresh(user)
    return UserOut.model_validate(user)
