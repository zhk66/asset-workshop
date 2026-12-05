from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user, require_roles
from app.core.storage import storage
from app.models.asset import BgmTrack
from app.models.auth import User, UserRole

router = APIRouter(prefix="/bgm", tags=["bgm"])


class BgmCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    object_key: str
    video_type: str = Field(min_length=1, max_length=64)
    mood: str | None = None
    duration_sec: float | None = None
    rights_verified: bool = True


def _serialize_bgm(track: BgmTrack, score: int = 0) -> dict:
    ext = ".mp3" if track.object_key.lower().endswith(".mp3") else ".wav"
    dl_name = f"{track.title}{ext}"
    return {
        "id": track.id,
        "title": track.title,
        "object_key": track.object_key,
        "video_type": track.video_type,
        "mood": track.mood,
        "duration_sec": track.duration_sec,
        "rights_verified": track.rights_verified,
        "match_score": score,
        "preview_url": storage.generate_preview_url(track.object_key, expires_in=3600),
        "download_url": storage.generate_preview_url(track.object_key, expires_in=3600, download_filename=dl_name),
    }


@router.get("")
async def list_bgm(
    video_type: str | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    stmt = select(BgmTrack).where(BgmTrack.team_id == current_user.team_id)
    if video_type:
        stmt = stmt.where(BgmTrack.video_type == video_type)
    stmt = stmt.order_by(BgmTrack.id.desc())
    tracks = (await db.execute(stmt)).scalars().all()
    return [_serialize_bgm(t) for t in tracks]


@router.get("/recommend")
async def recommend_bgm(
    video_type: str = Query(default="痛点养护"),
    limit: int = Query(default=5, ge=1, le=20),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Recommend top BGM tracks by video type so operators/editors can audition & pick freely."""
    res = await db.execute(
        select(BgmTrack).where(
            BgmTrack.team_id == current_user.team_id,
            BgmTrack.rights_verified.is_(True),
        )
    )
    tracks = list(res.scalars().all())

    scored: list[tuple[int, BgmTrack]] = []
    vt = video_type.strip()
    for t in tracks:
        if t.video_type == vt:
            score = 100
        elif vt and (vt in t.video_type or t.video_type in vt):
            score = 80
        else:
            score = 50
        scored.append((score, t))

    scored.sort(key=lambda pair: (-pair[0], pair[1].id))
    return [_serialize_bgm(t, score=s) for s, t in scored[:limit]]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_bgm(
    payload: BgmCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    expected_prefix = f"team_{current_user.team_id}/"
    if not payload.object_key.startswith(expected_prefix) or ".." in payload.object_key:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="非法的 BGM 对象路径")

    track = BgmTrack(
        team_id=current_user.team_id,
        title=payload.title,
        object_key=payload.object_key,
        video_type=payload.video_type,
        mood=payload.mood,
        duration_sec=payload.duration_sec,
        rights_verified=payload.rights_verified,
    )
    db.add(track)
    await db.commit()
    await db.refresh(track)
    return _serialize_bgm(track)


@router.delete("/{track_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_bgm(
    track_id: int,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> None:
    res = await db.execute(
        select(BgmTrack).where(BgmTrack.id == track_id, BgmTrack.team_id == current_user.team_id)
    )
    track = res.scalar_one_or_none()
    if track is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="BGM 不存在")
    await db.delete(track)
    await db.commit()
