import asyncio
from pathlib import Path
import subprocess
import tempfile
from typing import Literal
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import get_current_user, require_roles
from app.core.storage import storage
from app.models.asset import Asset, BgmTrack
from app.models.auth import User, UserRole
from app.services.local_gpu_audio import (
    get_local_gpu_capabilities,
    separate_vocals_and_bgm,
    transcribe_video_to_asr_slices,
)
from app.services.media_ffmpeg import (
    clip_segment_from_asset,
    compose_clips_with_av_selection,
    concat_assets_to_finished,
    extract_bgm_from_asset,
    repair_rejected_video_and_save,
    run_quick_separate_av_local,
    split_long_video_to_clips,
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


@router.get("/gpu-status")
async def api_local_gpu_status(
    _current_user: User = Depends(get_current_user),
) -> dict:
    """Report local RTX 3060 CUDA, Faster-Whisper ASR, and Demucs vocal/BGM separation readiness."""
    return get_local_gpu_capabilities()


class AssetIdRequest(BaseModel):
    asset_id: int


@router.post("/transcribe-asr")
async def api_transcribe_asset_local_asr(
    payload: AssetIdRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Run local FREE Faster-Whisper ASR on an uploaded video asset -> verbatim Chinese + atomic slices."""
    res = await db.execute(
        select(Asset).where(Asset.id == payload.asset_id, Asset.team_id == current_user.team_id)
    )
    asset = res.scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="素材不存在")

    work_root = Path(r"D:\AGY_Work")
    work_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aw_api_asr_", dir=str(work_root)) as tmp:
        in_path = Path(tmp) / "src.mp4"
        try:
            storage.download_to_file(asset.object_key, str(in_path))
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"拉取源视频失败：{exc}") from exc
        try:
            asr = await asyncio.to_thread(transcribe_video_to_asr_slices, in_path)
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc
    return {"asset_id": asset.id, "asset_title": asset.title, **asr}


@router.post("/separate-tracks")
async def api_separate_asset_three_tracks(
    payload: AssetIdRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Local FREE 3-track separation on an uploaded video asset:
      1. Pure muted video clip (MP4 `-an`)
      2. Pure vocal speech (MP3 via Demucs `htdemucs`)
      3. Pure BGM accompaniment (MP3 via Demucs `htdemucs`)
    """
    res = await db.execute(
        select(Asset).where(Asset.id == payload.asset_id, Asset.team_id == current_user.team_id)
    )
    asset = res.scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="素材不存在")

    settings = get_settings()
    uid = uuid.uuid4().hex[:8]
    work_root = Path(r"D:\AGY_Work")
    work_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aw_api_sep_", dir=str(work_root)) as tmp:
        tmp_dir = Path(tmp)
        in_path = tmp_dir / "src.mp4"
        try:
            storage.download_to_file(asset.object_key, str(in_path))
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"拉取源视频失败：{exc}") from exc

        muted_mp4 = tmp_dir / "muted.mp4"
        vp = subprocess.run(
            [settings.ffmpeg_bin, "-y", "-i", str(in_path), "-an", "-c:v", "copy", str(muted_mp4)],
            capture_output=True,
            text=True,
            timeout=45,
        )
        if vp.returncode != 0 or not muted_mp4.exists():
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="提取纯画面失败")

        try:
            sep = await asyncio.to_thread(separate_vocals_and_bgm, in_path, tmp_dir / "stems")
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc

        v_key = f"team_{current_user.team_id}/stems/asset_{asset.id}_{uid}_video.mp4"
        voc_key = f"team_{current_user.team_id}/stems/asset_{asset.id}_{uid}_vocals.mp3"
        bgm_key = f"team_{current_user.team_id}/stems/asset_{asset.id}_{uid}_bgm.mp3"
        storage.upload_file(str(muted_mp4), v_key, content_type="video/mp4")
        storage.upload_file(str(sep["vocals_mp3"]), voc_key, content_type="audio/mpeg")
        storage.upload_file(str(sep["bgm_mp3"]), bgm_key, content_type="audio/mpeg")

    safe = asset.title[:35].replace("/", "_").replace("\\", "_")
    return {
        "asset_id": asset.id,
        "provider": sep["provider"],
        "device": sep["device"],
        "elapsed_sec": sep["elapsed_sec"],
        "video_object_key": v_key,
        "video_url": storage.generate_preview_url(v_key),
        "video_download_url": storage.generate_preview_url(v_key, download_filename=f"{safe}-纯画面.mp4"),
        "vocals_object_key": voc_key,
        "vocals_url": storage.generate_preview_url(voc_key),
        "vocals_download_url": storage.generate_preview_url(voc_key, download_filename=f"{safe}-纯人声.mp3"),
        "bgm_object_key": bgm_key,
        "bgm_url": storage.generate_preview_url(bgm_key),
        "bgm_download_url": storage.generate_preview_url(bgm_key, download_filename=f"{safe}-纯BGM.mp3"),
    }


class AutoSplitLongVideoRequest(BaseModel):
    source_asset_id: int
    segment_sec: float = Field(default=15.0, ge=3.0, le=60.0)
    mode: Literal["fixed", "scene"] = "fixed"
    max_clips: int = Field(default=24, ge=1, le=40)
    product_name: str | None = None


class RemixClipSelectionItem(BaseModel):
    asset_id: int
    slot: str = Field(default="A", max_length=16)  # A..G or custom label
    audio_mode: Literal["keep", "mute"] = "keep"


class ClipRemixComposeRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    items: list[RemixClipSelectionItem] = Field(min_length=1, max_length=20)
    bgm_object_key: str | None = None
    bgm_track_id: int | None = None
    bgm_volume: float = Field(default=0.25, ge=0.05, le=1.0)
    color_filter: Literal["none", "warm_clean", "cool_sharp", "vivid_ad"] = "warm_clean"


def _serialize_split_clip(clip: Asset) -> dict:
    tags = clip.tags or {}
    safe = clip.title[:36].replace("/", "_").replace("\\", "_")
    return {
        "id": clip.id,
        "title": clip.title,
        "product_name": clip.product_name,
        "slot_hint": clip.slot_hint,
        "default_slot": tags.get("default_slot") or "reserve",
        "split_index": tags.get("split_index"),
        "start_sec": tags.get("start_sec"),
        "end_sec": tags.get("end_sec"),
        "duration_sec": clip.duration_sec,
        "file_md5": clip.file_md5,
        "object_key": clip.object_key,
        "preview_url": storage.generate_preview_url(clip.object_key),
        "download_url": storage.generate_preview_url(clip.object_key, download_filename=f"{safe}.mp4"),
        "parent_asset_id": tags.get("parent_asset_id") or tags.get("source_asset_id"),
    }


@router.post("/auto-split-long-video", status_code=status.HTTP_201_CREATED)
async def api_auto_split_long_video(
    payload: AutoSplitLongVideoRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Phase 7A: Automatically split a downloaded/uploaded long remix video into multiple
    spliceable ~15s short clips for A–G / reserve selection & remixing.
    """
    res = await db.execute(
        select(Asset).where(Asset.id == payload.source_asset_id, Asset.team_id == current_user.team_id)
    )
    source_asset = res.scalar_one_or_none()
    if source_asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="源长视频不存在")

    try:
        clips = await split_long_video_to_clips(
            db=db,
            user=current_user,
            source_asset=source_asset,
            segment_sec=payload.segment_sec,
            mode=payload.mode,
            max_clips=payload.max_clips,
            product_name=payload.product_name,
        )
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return {
        "source_asset_id": source_asset.id,
        "source_title": source_asset.title,
        "product_name": source_asset.product_name or payload.product_name,
        "segment_sec": payload.segment_sec,
        "mode": payload.mode,
        "clip_count": len(clips),
        "clips": [_serialize_split_clip(c) for c in clips],
    }


@router.get("/split-clips/{source_asset_id}")
async def api_list_split_clips_for_source(
    source_asset_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """List existing short clips previously split from `source_asset_id` (ordered by split_index)."""
    res = await db.execute(
        select(Asset)
        .where(
            Asset.team_id == current_user.team_id,
            Asset.status != "deleted",
        )
        .order_by(Asset.id.asc())
    )
    matched: list[Asset] = []
    for a in res.scalars().all():
        tags = a.tags or {}
        if tags.get("parent_asset_id") == source_asset_id or tags.get("source_asset_id") == source_asset_id:
            if tags.get("split_index") is not None:
                matched.append(a)
    matched.sort(key=lambda x: (int((x.tags or {}).get("split_index") or 999), x.id))
    return [_serialize_split_clip(c) for c in matched]


@router.post("/quick-separate-av")
async def api_quick_separate_av(
    payload: AssetIdRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Instant (<1s) FFmpeg picture/audio separation when an editor clicks a short clip:
    returns pure muted video (MP4) + separated audio/BGM track (MP3), cached in asset tags.
    """
    res = await db.execute(
        select(Asset).where(Asset.id == payload.asset_id, Asset.team_id == current_user.team_id)
    )
    asset = res.scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="短片素材不存在")

    tags = dict(asset.tags or {})
    cached = tags.get("quick_av_split") if isinstance(tags.get("quick_av_split"), dict) else None
    safe = asset.title[:35].replace("/", "_").replace("\\", "_")
    if cached and cached.get("video_object_key"):
        v_key = cached["video_object_key"]
        a_key = cached.get("audio_object_key")
        return {
            "asset_id": asset.id,
            "cached": True,
            "has_audio": bool(a_key),
            "video_object_key": v_key,
            "video_url": storage.generate_preview_url(v_key),
            "video_download_url": storage.generate_preview_url(v_key, download_filename=f"{safe}-纯画面.mp4"),
            "audio_object_key": a_key,
            "audio_url": storage.generate_preview_url(a_key) if a_key else None,
            "audio_download_url": (
                storage.generate_preview_url(a_key, download_filename=f"{safe}-分离音频.mp3") if a_key else None
            ),
        }

    uid = uuid.uuid4().hex[:8]
    work_root = Path(r"D:\AGY_Work")
    work_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aw_qav_", dir=str(work_root)) as tmp:
        tmp_dir = Path(tmp)
        in_path = tmp_dir / "src.mp4"
        muted_mp4 = tmp_dir / "muted.mp4"
        audio_mp3 = tmp_dir / "audio.mp3"
        try:
            storage.download_to_file(asset.object_key, str(in_path))
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"拉取短片失败：{exc}") from exc

        try:
            meta = await asyncio.to_thread(run_quick_separate_av_local, in_path, muted_mp4, audio_mp3)
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc

        v_key = f"team_{current_user.team_id}/stems/qav_{asset.id}_{uid}_video.mp4"
        storage.upload_file(str(muted_mp4), v_key, content_type="video/mp4")
        a_key: str | None = None
        if meta.get("has_audio") and audio_mp3.exists():
            a_key = f"team_{current_user.team_id}/stems/qav_{asset.id}_{uid}_audio.mp3"
            storage.upload_file(str(audio_mp3), a_key, content_type="audio/mpeg")

    tags["quick_av_split"] = {"video_object_key": v_key, "audio_object_key": a_key}
    asset.tags = tags
    await db.commit()

    return {
        "asset_id": asset.id,
        "cached": False,
        "has_audio": bool(a_key),
        "video_object_key": v_key,
        "video_url": storage.generate_preview_url(v_key),
        "video_download_url": storage.generate_preview_url(v_key, download_filename=f"{safe}-纯画面.mp4"),
        "audio_object_key": a_key,
        "audio_url": storage.generate_preview_url(a_key) if a_key else None,
        "audio_download_url": (
            storage.generate_preview_url(a_key, download_filename=f"{safe}-分离音频.mp3") if a_key else None
        ),
    }


@router.post("/clip-remix-compose", status_code=status.HTTP_201_CREATED)
async def api_clip_remix_compose(
    payload: ClipRemixComposeRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Phase 7A: Compose selected A–G short clips (with per-clip keep/mute visual choice
    and optional separated BGM audio track) into a brand-new remix MP4.
    """
    asset_ids = [it.asset_id for it in payload.items]
    res = await db.execute(
        select(Asset).where(Asset.id.in_(asset_ids), Asset.team_id == current_user.team_id)
    )
    assets_map = {a.id: a for a in res.scalars().all()}
    clip_specs: list[tuple[Asset, str, str]] = []
    for it in payload.items:
        asset = assets_map.get(it.asset_id)
        if asset is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"短片素材 #{it.asset_id} 不存在")
        clip_specs.append((asset, it.slot, it.audio_mode))

    # Enforce strict same-product consistency
    products = {a.product_name.strip() for a, _, _ in clip_specs if a.product_name and a.product_name.strip()}
    if len(products) > 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"同产品硬校验拦截：禁止混拼不同产品的短片（检测到：{' / '.join(sorted(products))}）",
        )

    bgm_obj_key: str | None = None
    if payload.bgm_object_key:
        expected_prefix = f"team_{current_user.team_id}/"
        if not payload.bgm_object_key.startswith(expected_prefix):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="所选分离 BGM 越权或不属于当前团队")
        bgm_obj_key = payload.bgm_object_key

    bgm_track: BgmTrack | None = None
    if payload.bgm_track_id is not None:
        b_res = await db.execute(
            select(BgmTrack).where(BgmTrack.id == payload.bgm_track_id, BgmTrack.team_id == current_user.team_id)
        )
        bgm_track = b_res.scalar_one_or_none()
        if bgm_track is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="所选 BGM 音轨不存在")

    try:
        finished = await compose_clips_with_av_selection(
            db=db,
            user=current_user,
            clip_specs=clip_specs,
            title=payload.title,
            bgm_object_key=bgm_obj_key,
            bgm_track=bgm_track,
            color_filter=payload.color_filter,
            bgm_volume=payload.bgm_volume,
        )
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc

    safe = finished.title[:40].replace("/", "_").replace("\\", "_")
    return {
        "id": finished.id,
        "title": finished.title,
        "product_name": finished.product_name,
        "duration_sec": finished.duration_sec,
        "file_md5": finished.file_md5,
        "file_size_bytes": finished.file_size_bytes,
        "preview_url": storage.generate_preview_url(finished.object_key),
        "download_url": storage.generate_preview_url(finished.object_key, download_filename=f"{safe}.mp4"),
    }
