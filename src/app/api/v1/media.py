from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user, require_roles
from app.core.storage import storage
from app.models.asset import Asset, BgmTrack
from app.models.auth import User, UserRole
from app.services.media_ffmpeg import (
    clip_segment_from_asset,
    concat_assets_to_finished,
    extract_bgm_from_asset,
    repair_rejected_video_and_save,
)

router = APIRouter(prefix="/media", tags=["media-ffmpeg"])


class ExtractBgmRequest(BaseModel):
    source_asset_id: int
    title: str = Field(min_length=1, max_length=200)
    video_type: str = Field(default="痛点养护", max_length=64)
    mood: str | None = None


class ClipSegmentRequest(BaseModel):
    source_asset_id: int
    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(gt=0.5)
    title: str = Field(min_length=1, max_length=200)
    slot_hint: str | None = None
    category: str | None = None


class ConcatVideosRequest(BaseModel):
    source_asset_ids: list[int] = Field(min_length=1, max_length=15)
    title: str = Field(min_length=1, max_length=200)
    bgm_track_id: int | None = None
    color_filter: Literal["none", "warm_clean", "cool_sharp", "vivid_ad"] = "warm_clean"
    enforce_100_180_guard: bool = True


@router.post("/extract-bgm", status_code=status.HTTP_201_CREATED)
async def api_extract_bgm_from_mp4(
    payload: ExtractBgmRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(Asset).where(Asset.id == payload.source_asset_id, Asset.team_id == current_user.team_id)
    )
    asset = res.scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="源视频不存在")

    try:
        mood_tag = f"{(payload.mood or '提取BGM').strip()} [asset:{asset.id}]"
        track = await extract_bgm_from_asset(
            db=db,
            user=current_user,
            source_asset=asset,
            title=payload.title,
            video_type=payload.video_type,
            mood=mood_tag,
        )
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc

    return {
        "id": track.id,
        "title": track.title,
        "video_type": track.video_type,
        "duration_sec": track.duration_sec,
        "object_key": track.object_key,
        "preview_url": storage.generate_preview_url(track.object_key),
    }


@router.post("/clip-segment", status_code=status.HTTP_201_CREATED)
async def api_clip_segment_from_mp4(
    payload: ClipSegmentRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if payload.end_sec <= payload.start_sec:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="结束时间必须大于开始时间")

    res = await db.execute(
        select(Asset).where(Asset.id == payload.source_asset_id, Asset.team_id == current_user.team_id)
    )
    asset = res.scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="源视频不存在")

    try:
        clip = await clip_segment_from_asset(
            db=db,
            user=current_user,
            source_asset=asset,
            start_sec=payload.start_sec,
            end_sec=payload.end_sec,
            title=payload.title,
            slot_hint=payload.slot_hint,
            category=payload.category,
        )
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc

    return {
        "id": clip.id,
        "title": clip.title,
        "duration_sec": clip.duration_sec,
        "file_md5": clip.file_md5,
        "slot_hint": clip.slot_hint,
        "preview_url": storage.generate_preview_url(clip.object_key),
    }


@router.post("/concat-videos", status_code=status.HTTP_201_CREATED)
async def api_concat_videos(
    payload: ConcatVideosRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(Asset).where(
            Asset.id.in_(payload.source_asset_ids),
            Asset.team_id == current_user.team_id,
        )
    )
    assets_map = {a.id: a for a in res.scalars().all()}
    ordered_assets: list[Asset] = []
    for aid in payload.source_asset_ids:
        if aid not in assets_map:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"片段素材 #{aid} 不存在")
        ordered_assets.append(assets_map[aid])

    # Hard check: all clips concatenated into one video MUST belong to the exact same product
    products = {a.product_name.strip() for a in ordered_assets if a.product_name and a.product_name.strip()}
    if len(products) > 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"同产品硬校验拦截：禁止将不同产品的片段混拼到同一视频（检测到产品：{' / '.join(sorted(products))}）",
        )

    if payload.enforce_100_180_guard:
        known_durs = [a.duration_sec for a in ordered_assets]
        if all(d is not None for d in known_durs):
            total_dur = sum(float(d or 0.0) for d in known_durs)
            if not (100.0 <= total_dur <= 180.0):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"拼接总时长 {total_dur:.1f}s 不在 100s–180s（1分40秒～3分钟）规范范围内",
                )

    bgm_track: BgmTrack | None = None
    if payload.bgm_track_id is not None:
        b_res = await db.execute(
            select(BgmTrack).where(
                BgmTrack.id == payload.bgm_track_id,
                BgmTrack.team_id == current_user.team_id,
            )
        )
        bgm_track = b_res.scalar_one_or_none()
        if bgm_track is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="所选 BGM 不存在")

    try:
        finished = await concat_assets_to_finished(
            db=db,
            user=current_user,
            source_assets=ordered_assets,
            title=payload.title,
            bgm_track=bgm_track,
            color_filter=payload.color_filter,
        )
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc

    return {
        "id": finished.id,
        "title": finished.title,
        "duration_sec": finished.duration_sec,
        "file_md5": finished.file_md5,
        "file_size_bytes": finished.file_size_bytes,
        "preview_url": storage.generate_preview_url(finished.object_key),
    }


@router.post("/repair-rejected-video", status_code=status.HTTP_201_CREATED)
async def api_repair_rejected_video(
    file: UploadFile = File(...),
    title: str = Form(default=""),
    product_name: str = Form(default=""),
    violation_ranges: str = Form(default=""),
    color_filter: Literal["none", "warm_clean", "cool_sharp", "vivid_ad"] = Form(default="warm_clean"),
    subtle_dedup_crop: bool = Form(default=True),
    normalize_audio: bool = Form(default=True),
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Operator one-click repair for rejected videos:
    - Excises exact violation seconds if provided (e.g. '00:00-00:03; 00:30-00:32').
    - Re-encodes to Tencent-compliant H.264/yuv420p/30fps/AAC44.1kHz + faststart + A/V sync + loudnorm + new MD5.
    - Enforces mandatory ffprobe health check before uploading to MinIO so uploaded video is guaranteed healthy.
    """
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="上传文件为空")

    final_title = title.strip() or f"{(file.filename or 'rejected').rsplit('.', 1)[0]}-已修复正常版"
    try:
        asset, report = await repair_rejected_video_and_save(
            db=db,
            user=current_user,
            raw_bytes=raw,
            title=final_title,
            product_name=product_name.strip() or None,
            violation_ranges_str=violation_ranges.strip() or None,
            color_filter=color_filter,
            subtle_dedup_crop=subtle_dedup_crop,
            normalize_audio=normalize_audio,
        )
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return {
        "asset": {
            "id": asset.id,
            "title": asset.title,
            "product_name": asset.product_name,
            "duration_sec": asset.duration_sec,
            "file_md5": asset.file_md5,
            "file_size_bytes": asset.file_size_bytes,
            "preview_url": storage.generate_preview_url(asset.object_key),
        },
        "repair_report": report,
    }
