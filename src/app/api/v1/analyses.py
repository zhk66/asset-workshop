import asyncio
from pathlib import Path
import subprocess
import tempfile

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import get_current_user
from app.core.storage import storage
from app.models.asset import Asset, AssetAnalysis
from app.models.auth import User
from app.schemas.api import Otc12SemanticRequest
from app.services.analyzer import analyze_asset_once, analyze_otc12_semantic
from app.services.local_gpu_audio import separate_vocals_and_bgm

router = APIRouter(prefix="/analyses", tags=["analyses"])


def _serialize(a: AssetAnalysis, asset: Asset | None = None, reused: bool = False) -> dict:
    return {
        "id": a.id,
        "asset_id": a.asset_id,
        "asset_title": asset.title if asset else None,
        "category": asset.category if asset else None,
        "product_name": asset.product_name if asset else None,
        "status": a.status,
        "asr_text": a.asr_text,
        "segments": a.segments_json,
        "highlights": a.highlights_json,
        "hook_type": a.hook_type,
        "selling_points": a.selling_points,
        "provider_model": a.provider_model,
        "reused_from_cache": reused,
        "updated_at": a.updated_at,
    }


@router.get("")
async def list_analyses(
    category: str | None = None,
    hook_type: str | None = None,
    keyword: str | None = None,
    limit: int = Query(default=30, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    stmt = (
        select(AssetAnalysis, Asset)
        .join(Asset, Asset.id == AssetAnalysis.asset_id)
        .where(AssetAnalysis.team_id == current_user.team_id)
    )
    if category:
        stmt = stmt.where(Asset.category == category)
    if hook_type:
        stmt = stmt.where(AssetAnalysis.hook_type.ilike(f"%{hook_type}%"))
    if keyword:
        stmt = stmt.where(Asset.title.ilike(f"%{keyword}%") | AssetAnalysis.asr_text.ilike(f"%{keyword}%"))
    stmt = stmt.order_by(AssetAnalysis.updated_at.desc()).limit(limit)
    rows = (await db.execute(stmt)).all()
    return [_serialize(an, asset, reused=True) for an, asset in rows]


@router.get("/{asset_id}")
async def get_asset_analysis(
    asset_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(AssetAnalysis, Asset)
        .join(Asset, Asset.id == AssetAnalysis.asset_id)
        .where(AssetAnalysis.asset_id == asset_id, AssetAnalysis.team_id == current_user.team_id)
    )
    row = res.first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="该素材尚未完成拆解")
    return _serialize(row[0], row[1], reused=True)


@router.post("/{asset_id}/run")
async def run_asset_analysis(
    asset_id: int,
    force: bool = False,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(Asset).where(Asset.id == asset_id, Asset.team_id == current_user.team_id)
    )
    asset = res.scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="素材不存在")

    analysis, reused = await analyze_asset_once(db, asset=asset, force=force)
    return _serialize(analysis, asset=asset, reused=reused)


@router.post("/{asset_id}/otc12-semantic")
async def run_otc12_semantic_analysis(
    asset_id: int,
    payload: Otc12SemanticRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Independent Gemma4 OTC 12-station semantic breakdown endpoint.
    Strictly separated from A-G production remix orchestration: preserves original order,
    native ASR timestamps, and outputs strict 5-field JSON objects.
    """
    res = await db.execute(
        select(Asset).where(Asset.id == asset_id, Asset.team_id == current_user.team_id)
    )
    asset = res.scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="素材不存在")

    req = payload or Otc12SemanticRequest()
    raw_slices = [s.model_dump() for s in req.asr_slices] if req.asr_slices else None
    return await analyze_otc12_semantic(
        db=db,
        asset=asset,
        asr_slices=raw_slices,
        force=req.force,
    )


@router.post("/{asset_id}/segments/{slot}/split-preview")
async def split_segment_video_and_bgm_preview(
    asset_id: int,
    slot: str,
    force: bool = False,
    separate_vocals_bgm: bool = False,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Physically split a clicked breakdown segment [start_sec, end_sec] into independent preview tracks:
      1. Left box: split pure-video clip (MP4 `-an`, cached in MinIO)
      2. Right box: separated segment audio track (MP3 `-vn`, cached in MinIO)
      3. Optional (`separate_vocals_bgm=true`): local RTX 3060 Demucs 3-track split into
         `vocals` (纯人声口播 MP3) + `bgm_only` (纯 BGM 伴奏 MP3)!
    """
    res = await db.execute(
        select(AssetAnalysis, Asset)
        .join(Asset, Asset.id == AssetAnalysis.asset_id)
        .where(AssetAnalysis.asset_id == asset_id, AssetAnalysis.team_id == current_user.team_id)
    )
    row = res.first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="该素材尚未完成拆解")

    analysis, asset = row
    slot_code = slot.zfill(2)
    seg = next((s for s in (analysis.segments_json or []) if str(s.get("slot")).zfill(2) == slot_code), None)
    if seg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"未找到 {slot_code} 号分镜")

    start_sec = max(0.0, float(seg.get("start_sec", 0.0)))
    end_sec = max(start_sec + 1.0, float(seg.get("end_sec", start_sec + 15.0)))
    duration = max(1.0, end_sec - start_sec)

    video_key = f"team_{current_user.team_id}/seg_preview/asset_{asset.id}_slot_{slot_code}_video.mp4"
    audio_key = f"team_{current_user.team_id}/seg_preview/asset_{asset.id}_slot_{slot_code}_bgm.mp3"
    vocals_key = f"team_{current_user.team_id}/seg_preview/asset_{asset.id}_slot_{slot_code}_vocals.mp3"
    bgm_only_key = f"team_{current_user.team_id}/seg_preview/asset_{asset.id}_slot_{slot_code}_bgm_only.mp3"
    safe_base = f"{asset.title[:40]}-分镜{slot_code}".replace("/", "_").replace("\\", "_")
    v_dl_name = f"{safe_base}-纯画面.mp4"
    a_dl_name = f"{safe_base}-原音轨.mp3"
    voc_dl_name = f"{safe_base}-纯人声.mp3"
    bgm_only_dl_name = f"{safe_base}-纯BGM伴奏.mp3"

    def _build_resp(eff_start_v: float, eff_dur_v: float, has_aud: bool, cached_flag: bool, sep_provider: str | None = None) -> dict:
        has_stems = storage.object_exists(vocals_key) and storage.object_exists(bgm_only_key)
        return {
            "asset_id": asset.id,
            "product_name": asset.product_name,
            "slot": slot_code,
            "title": seg.get("title"),
            "start_sec": round(eff_start_v, 1),
            "end_sec": round(eff_start_v + eff_dur_v, 1),
            "duration_sec": round(eff_dur_v, 1),
            "video_object_key": video_key,
            "video_url": storage.generate_preview_url(video_key),
            "video_download_url": storage.generate_preview_url(video_key, download_filename=v_dl_name),
            "audio_object_key": audio_key if has_aud else None,
            "audio_url": storage.generate_preview_url(audio_key) if has_aud else None,
            "audio_download_url": storage.generate_preview_url(audio_key, download_filename=a_dl_name) if has_aud else None,
            "has_audio": has_aud,
            "has_separated_stems": has_stems,
            "vocals_object_key": vocals_key if has_stems else None,
            "vocals_url": storage.generate_preview_url(vocals_key) if has_stems else None,
            "vocals_download_url": storage.generate_preview_url(vocals_key, download_filename=voc_dl_name) if has_stems else None,
            "bgm_only_object_key": bgm_only_key if has_stems else None,
            "bgm_only_url": storage.generate_preview_url(bgm_only_key) if has_stems else None,
            "bgm_only_download_url": storage.generate_preview_url(bgm_only_key, download_filename=bgm_only_dl_name) if has_stems else None,
            "separation_provider": sep_provider,
            "cached": cached_flag,
        }

    video_cached = storage.object_exists(video_key)
    stems_cached = storage.object_exists(vocals_key) and storage.object_exists(bgm_only_key)
    if not force and video_cached and (not separate_vocals_bgm or stems_cached):
        return _build_resp(start_sec, duration, storage.object_exists(audio_key), True)

    settings = get_settings()
    work_root = Path(r"D:\AGY_Work")
    work_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aw_seg_split_", dir=str(work_root)) as tmp:
        tmp_dir = Path(tmp)
        eff_start = start_sec
        eff_dur = duration
        out_audio = tmp_dir / "segment_bgm.mp3"

        if not force and video_cached and storage.object_exists(audio_key):
            # Reuse cached segment audio directly for Demucs separation!
            storage.download_to_file(audio_key, str(out_audio))
            has_audio = True
        else:
            in_path = tmp_dir / "source.mp4"
            try:
                storage.download_to_file(asset.object_key, str(in_path))
            except Exception as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"该素材在 MinIO 中暂无真实视频文件，无法物理拆分预览：{exc}",
                ) from exc

            probe = subprocess.run(
                [
                    settings.ffprobe_bin,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(in_path),
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
            real_dur = None
            if probe.returncode == 0 and probe.stdout.strip():
                try:
                    real_dur = float(probe.stdout.strip())
                except ValueError:
                    real_dur = None

            if real_dur is not None and real_dur > 0:
                if eff_start >= real_dur:
                    slot_idx = max(0, min(6, int(slot_code) - 1)) if slot_code.isdigit() else 0
                    seg_step = real_dur / 7.0
                    eff_start = round(slot_idx * seg_step, 2)
                    eff_dur = max(1.0, round(seg_step, 2))
                else:
                    eff_dur = max(1.0, min(duration, real_dur - eff_start))

            out_video = tmp_dir / "segment.mp4"
            v_proc = subprocess.run(
                [
                    settings.ffmpeg_bin,
                    "-y",
                    "-ss",
                    f"{eff_start:.2f}",
                    "-t",
                    f"{eff_dur:.2f}",
                    "-i",
                    str(in_path),
                    "-an",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "24",
                    "-movflags",
                    "+faststart",
                    str(out_video),
                ],
                capture_output=True,
                text=True,
                timeout=45,
            )
            if v_proc.returncode != 0 or not out_video.exists() or out_video.stat().st_size == 0:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"FFmpeg 拆分分镜画面失败：{v_proc.stderr[-300:]}",
                )
            storage.upload_file(str(out_video), video_key, content_type="video/mp4")

            a_proc = subprocess.run(
                [
                    settings.ffmpeg_bin,
                    "-y",
                    "-ss",
                    f"{eff_start:.2f}",
                    "-t",
                    f"{eff_dur:.2f}",
                    "-i",
                    str(in_path),
                    "-vn",
                    "-acodec",
                    "libmp3lame",
                    "-q:a",
                    "4",
                    str(out_audio),
                ],
                capture_output=True,
                text=True,
                timeout=45,
            )
            has_audio = a_proc.returncode == 0 and out_audio.exists() and out_audio.stat().st_size > 128
            if has_audio:
                storage.upload_file(str(out_audio), audio_key, content_type="audio/mpeg")

        sep_provider = None
        if separate_vocals_bgm and has_audio:
            try:
                sep_dir = tmp_dir / "demucs_out"
                sep_res = await asyncio.to_thread(separate_vocals_and_bgm, out_audio, sep_dir)
                storage.upload_file(str(sep_res["vocals_mp3"]), vocals_key, content_type="audio/mpeg")
                storage.upload_file(str(sep_res["bgm_mp3"]), bgm_only_key, content_type="audio/mpeg")
                sep_provider = sep_res.get("provider")
            except Exception as exc:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"本地 GPU Demucs 音轨分离失败：{exc}",
                ) from exc

    return _build_resp(eff_start, eff_dur, has_audio, False, sep_provider)
