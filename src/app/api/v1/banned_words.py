from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import require_roles
from app.models.asset import BannedWord
from app.models.auth import User, UserRole

router = APIRouter(prefix="/banned-words", tags=["banned-words"])


class BannedWordCreate(BaseModel):
    term: str = Field(min_length=1, max_length=128)
    category: str = Field(default="general", max_length=64)
    severity: Literal["high", "medium", "low"] = "high"
    suggestion: str | None = Field(default=None, max_length=256)


@router.get("")
async def list_banned_words(
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    res = await db.execute(
        select(BannedWord)
        .where(BannedWord.team_id == current_user.team_id)
        .order_by(BannedWord.reject_probability.desc(), BannedWord.id.desc())
    )
    return [
        {
            "id": w.id,
            "term": w.term,
            "category": w.category,
            "severity": w.severity,
            "source": w.source,
            "suggestion": w.suggestion,
            "submitted_count": w.submitted_count,
            "rejected_count": w.rejected_count,
            "reject_probability": w.reject_probability,
        }
        for w in res.scalars().all()
    ]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_banned_word(
    payload: BannedWordCreate,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    exists = await db.execute(
        select(BannedWord).where(
            BannedWord.team_id == current_user.team_id,
            BannedWord.term == payload.term.strip(),
        )
    )
    if exists.scalar_one_or_none() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该违禁词已存在")

    word = BannedWord(
        team_id=current_user.team_id,
        term=payload.term.strip(),
        category=payload.category,
        severity=payload.severity,
        source="manual",
        suggestion=payload.suggestion,
    )
    db.add(word)
    await db.commit()
    await db.refresh(word)
    return {
        "id": word.id,
        "term": word.term,
        "category": word.category,
        "severity": word.severity,
        "source": word.source,
        "suggestion": word.suggestion,
        "reject_probability": word.reject_probability,
    }


@router.delete("/{word_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_banned_word(
    word_id: int,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> None:
    res = await db.execute(
        select(BannedWord).where(BannedWord.id == word_id, BannedWord.team_id == current_user.team_id)
    )
    word = res.scalar_one_or_none()
    if word is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="词条不存在")
    await db.delete(word)
    await db.commit()
