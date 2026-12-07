from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user, require_roles
from app.models.auth import User, UserRole
from app.models.workflow_v2 import ComplianceTaboo

router = APIRouter(prefix="/taboos", tags=["compliance-taboos"])


class TabooCreateRequest(BaseModel):
    product_name: str = Field(default="通用", min_length=1, max_length=128)
    taboo_phrase: str = Field(min_length=1, max_length=255)
    safe_replacement: str | None = Field(default=None, max_length=255)


async def upsert_dedup_taboo(
    db: AsyncSession,
    team_id: int,
    product_name: str,
    taboo_phrase: str,
    safe_replacement: str | None = None,
    source_type: str = "manual",
    created_by: int | None = None,
) -> tuple[ComplianceTaboo, bool]:
    """Insert or deduplicate a team-wide compliance taboo by (team_id, product_name, taboo_phrase)."""
    prod = (product_name or "通用").strip() or "通用"
    phrase = taboo_phrase.strip()
    res = await db.execute(
        select(ComplianceTaboo).where(
            ComplianceTaboo.team_id == team_id,
            ComplianceTaboo.product_name == prod,
            ComplianceTaboo.taboo_phrase == phrase,
        )
    )
    existing = res.scalar_one_or_none()
    if existing is not None:
        existing.hit_count += 1
        if safe_replacement and safe_replacement.strip():
            existing.safe_replacement = safe_replacement.strip()
        await db.flush()
        return existing, True

    row = ComplianceTaboo(
        team_id=team_id,
        product_name=prod,
        taboo_phrase=phrase,
        safe_replacement=(safe_replacement or "").strip() or None,
        source_type=source_type,
        hit_count=1,
        created_by=created_by,
    )
    db.add(row)
    await db.flush()
    return row, False


def _serialize_taboo(t: ComplianceTaboo, deduplicated: bool = False) -> dict:
    return {
        "id": t.id,
        "product_name": t.product_name,
        "taboo_phrase": t.taboo_phrase,
        "safe_replacement": t.safe_replacement,
        "source_type": t.source_type,
        "hit_count": t.hit_count,
        "deduplicated": deduplicated,
        "created_at": t.created_at,
    }


@router.get("")
async def list_shared_taboos(
    product_name: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """List team-wide shared compliance taboos (all roles can view; automatically deduplicated)."""
    stmt = select(ComplianceTaboo).where(ComplianceTaboo.team_id == current_user.team_id)
    if product_name and product_name.strip():
        stmt = stmt.where(ComplianceTaboo.product_name.in_([product_name.strip(), "通用"]))
    res = await db.execute(
        stmt.order_by(ComplianceTaboo.hit_count.desc(), ComplianceTaboo.id.desc()).limit(300)
    )
    return [_serialize_taboo(t) for t in res.scalars().all()]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_or_dedup_taboo(
    payload: TabooCreateRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    row, dedup = await upsert_dedup_taboo(
        db=db,
        team_id=current_user.team_id,
        product_name=payload.product_name,
        taboo_phrase=payload.taboo_phrase,
        safe_replacement=payload.safe_replacement,
        source_type="manual",
        created_by=current_user.id,
    )
    await db.commit()
    await db.refresh(row)
    return _serialize_taboo(row, deduplicated=dedup)


@router.delete("/{taboo_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_taboo(
    taboo_id: int,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> None:
    res = await db.execute(
        select(ComplianceTaboo).where(
            ComplianceTaboo.id == taboo_id,
            ComplianceTaboo.team_id == current_user.team_id,
        )
    )
    row = res.scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="禁忌词记录不存在")
    await db.delete(row)
    await db.commit()
