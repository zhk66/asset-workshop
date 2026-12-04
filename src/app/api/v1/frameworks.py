from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.asset import Framework
from app.models.auth import User
from app.schemas.api import FrameworkOut

router = APIRouter(prefix="/frameworks", tags=["frameworks"])


@router.get("", response_model=list[FrameworkOut])
async def list_frameworks(
    category: str | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[FrameworkOut]:
    stmt = select(Framework).where(Framework.team_id == current_user.team_id)
    if category:
        stmt = stmt.where(Framework.category == category)
    stmt = stmt.order_by(Framework.category.asc(), Framework.id.asc())
    res = await db.execute(stmt)
    return [FrameworkOut.model_validate(f) for f in res.scalars().all()]
