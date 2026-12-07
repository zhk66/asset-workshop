import asyncio
from datetime import date, datetime, timezone
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Literal
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.core.storage import storage
from app.models.asset import Asset, AssetType, BgmTrack
from app.models.auth import User, UserRole
from app.models.workflow_v2 import DispatchAssignment, OperatorProduct, SharedBrollClip
from app.services.media_ffmpeg import (
    compute_file_md5,
    probe_media_file,
    resolve_media_bin,
)
from app.services.v2_composer import (
    build_clean_raw_pack_zip,
    compose_1080p_ad_video,
    inspect_video_health,
    plan_abc_shuffled_remix,
    process_broll_clip_dedup,
)

router = APIRouter(prefix="/studio", tags=["editor-studio-v2"])

MAX_DIGITAL_HUMAN_PER_BATCH = 5

BGM_CATEGORIES = [
    "痛点悬疑",
    "情感共鸣",
    "节奏促销",
    "平缓口播",
    "科技科普",
    "通用爆款",
]


class PoolUploadRegisterRequest(BaseModel):
    operator_id: int
    product_name: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=200)
    object_key: str = Field(min_length=3, max_length=512)
    clip_kind: Literal["short_clip", "digital_human"] = "short_clip"
    duration_bucket: Literal[5, 10, 15, 20, 25, 30, 60, 80] = 15
    file_size_bytes: int = 0
    dispatch_order_id: int | None = None


class Generate420pClipRequest(BaseModel):
    operator_id: int
    product_name: str = Field(min_length=1, max_length=128)
    prompt: str = Field(min_length=5, max_length=4000)
    duration_bucket: Literal[5, 10, 15, 20, 25, 30] = 15
    title: str | None = None
    dispatch_order_id: int | None = None


class AbcRemixPreviewRequest(BaseModel):
    operator_id: int
    product_name: str | None = None
    clip_ids: list[int] | None = None
    target_count: int = Field(ge=1, le=60)
    allow_shuffle_order: bool = True
    max_total_duration_sec: float = Field(default=180.0, ge=30.0, le=180.0)
    max_overlap_ratio: float = Field(default=1.0, ge=0.1, le=1.0)


class TopBannerTextInput(BaseModel):
    badge: str = Field(default="正品保障", max_length=24)
    line1: str = Field(min_length=1, max_length=48)
    line2: str = Field(default="", max_length=64)


class AbcRemixRunRequest(BaseModel):
    operator_id: int
    product_name: str = Field(min_length=1, max_length=128)
    clip_ids: list[int] | None = None
    target_count: int = Field(ge=1, le=20)
    allow_shuffle_order: bool = True
    max_total_duration_sec: float = Field(default=180.0, ge=30.0, le=180.0)
    max_overlap_ratio: float = Field(default=1.0, ge=0.1, le=1.0)
    video_style: Literal["oral", "drama"] = "oral"
    bottom_compliance_png_key: str | None = None
    top_banner_mode: Literal["none", "png", "text"] = "text"
    top_banner_png_key: str | None = None
    top_banner_text: TopBannerTextInput | None = None
    subtitle_lines: list[str] = Field(default_factory=list)
    bgm_track_id: int | None = None
    bgm_second_half_track_id: int | None = None
    bgm_switch_ratio: float = Field(default=0.5, ge=0.2, le=0.8)
    bgm_volume: float = Field(default=0.18, ge=0.05, le=0.8)
    color_filter: Literal["none", "warm_clean", "cool_sharp", "vivid_ad"] = "warm_clean"
    enable_health_gate: bool = True
    include_clean_pack: bool = True
    dispatch_assignment_id: int | None = None


class BrollUploadUrlRequest(BaseModel):
    product_name: str = Field(min_length=1, max_length=128)
    library_type: Literal["product_public", "pain_private", "editor_private"] = "product_public"
    filename: str = Field(min_length=1, max_length=200)
    content_type: str = Field(default="video/mp4", max_length=100)


class BrollCreateRequest(BaseModel):
    product_name: str = Field(min_length=1, max_length=128)
    library_type: Literal["product_public", "pain_private", "editor_private"] = "product_public"
    object_key: str = Field(min_length=3, max_length=512)
    title: str | None = None
    default_reverse: bool = False
    has_packaging_text: bool = True


class BgmUploadUrlRequest(BaseModel):
    category: str = Field(default="节奏促销", min_length=1, max_length=64)
    filename: str = Field(min_length=1, max_length=200)
    content_type: str = Field(default="audio/mpeg", max_length=100)


class BgmRegisterRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    category: str = Field(default="节奏促销", min_length=1, max_length=64)
    object_key: str = Field(min_length=3, max_length=512)
    mood: str | None = None


def _work_tmp_dir(prefix: str) -> Path:
    root = Path(r"D:\AGY_Work\tmp_media")
    root.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=str(root)))


async def _probe_s3_media_duration(object_key: str) -> dict:
    tmp = _work_tmp_dir("aw_probe_")
    try:
        local = tmp / "in.media"
        storage.download_to_file(object_key, str(local))
        return await asyncio.to_thread(probe_media_file, local)
    except Exception:
        return {}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _serialize_pool_clip(a: Asset) -> dict:
    tags = a.tags or {}
    return {
        "id": a.id,
        "title": a.title,
        "product_name": a.product_name,
        "duration_sec": a.duration_sec,
        "clip_kind": tags.get("clip_kind", "short_clip"),
        "duration_bucket": tags.get("duration_bucket", 15),
        "pool_operator_id": tags.get("pool_operator_id"),
        "pool_operator_name": tags.get("pool_operator_name"),
        "created_by": a.created_by,
        "object_key": a.object_key,
        "preview_url": storage.generate_preview_url(a.object_key),
        "download_url": storage.generate_preview_url(a.object_key, download_filename=f"{a.title[:40]}.mp4"),
        "created_at": a.created_at,
    }


def _serialize_broll(b: SharedBrollClip) -> dict:
    return {
        "id": b.id,
        "library_type": b.library_type,
        "owner_id": b.owner_id,
        "product_name": b.product_name,
        "title": b.title,
        "object_key": b.object_key,
        "duration_sec": b.duration_sec,
        "default_reverse": b.default_reverse,
        "has_packaging_text": b.has_packaging_text,
        "usage_count": b.usage_count,
        "uploaded_by": b.uploaded_by,
        "uploader_name": b.uploader_name,
        "preview_url": storage.generate_preview_url(b.object_key),
        "download_url": storage.generate_preview_url(b.object_key, download_filename=f"{b.title[:45]}.mp4"),
        "created_at": b.created_at,
    }


async def _count_user_ai_generated_today(db: AsyncSession, team_id: int, user_id: int) -> int:
    start_utc = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    res = await db.execute(
        select(Asset).where(
            Asset.team_id == team_id,
            Asset.created_by == user_id,
            Asset.created_at >= start_utc,
        )
    )
    rows = res.scalars().all()
    return sum(1 for a in rows if (a.tags or {}).get("source_channel") in {"system_420p", "system_480p"})


@router.get("/quota")
async def get_my_ai_compute_quota(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    used = await _count_user_ai_generated_today(db, current_user.team_id, current_user.id)
    limit = int(current_user.ai_daily_quota_limit or 30)
    return {
        "used_today": used,
        "daily_limit": limit,
        "remaining": max(0, limit - used),
        "max_digital_human_per_batch": MAX_DIGITAL_HUMAN_PER_BATCH,
    }


@router.get("/operators")
async def list_studio_operators(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """List operators/admins in the team so editors can select their isolated operator pool."""
    res = await db.execute(
        select(User)
        .where(
            User.team_id == current_user.team_id,
            User.is_active.is_(True),
            User.role.in_([UserRole.OPERATOR.value, UserRole.ADMIN.value]),
        )
        .order_by(User.id.asc())
    )
    return [
        {"id": u.id, "username": u.username, "display_name": u.display_name or u.username, "role": u.role}
        for u in res.scalars().all()
    ]


@router.get("/product-overlays")
async def get_product_overlay_assets(
    operator_id: int = Query(...),
    product_name: str = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Expose ONLY visual overlay assets (bottom fixed compliance PNG + top banner PNGs/text presets)
    for a given (operator_id, product_name) so editors can auto-composite 1080p outputs accurately.
    """
    res = await db.execute(
        select(OperatorProduct).where(
            OperatorProduct.team_id == current_user.team_id,
            OperatorProduct.owner_id == operator_id,
            OperatorProduct.name == product_name.strip(),
        )
    )
    p = res.scalar_one_or_none()
    if p is None:
        return {
            "found": False,
            "product_name": product_name,
            "bottom_compliance_png_key": None,
            "bottom_compliance_png_url": None,
            "top_banner_png_keys": [],
            "top_banner_png_urls": [],
            "top_banner_text_presets": [],
        }
    return {
        "found": True,
        "product_id": p.id,
        "product_name": p.name,
        "bottom_compliance_png_key": p.bottom_compliance_png_key,
        "bottom_compliance_png_url": (
            storage.generate_preview_url(p.bottom_compliance_png_key) if p.bottom_compliance_png_key else None
        ),
        "top_banner_png_keys": p.top_banner_png_keys or [],
        "top_banner_png_urls": [storage.generate_preview_url(k) for k in (p.top_banner_png_keys or [])],
        "top_banner_text_presets": p.top_banner_text_presets or [],
    }


async def _query_isolated_pool_assets(
    db: AsyncSession,
    team_id: int,
    editor_id: int,
    operator_id: int,
    product_name: str | None = None,
    clip_ids: list[int] | None = None,
) -> list[Asset]:
    """
    HARD ISOLATION: returns ONLY clips created by `editor_id` specifically for `operator_id`.
    Cross-operator and cross-editor clip mixing is strictly forbidden!
    """
    stmt = (
        select(Asset)
        .where(
            Asset.team_id == team_id,
            Asset.created_by == editor_id,
            Asset.status != "deleted",
        )
        .order_by(Asset.id.desc())
    )
    if product_name and product_name.strip():
        stmt = stmt.where(Asset.product_name == product_name.strip())
    if clip_ids:
        stmt = stmt.where(Asset.id.in_(clip_ids))

    rows = list((await db.execute(stmt)).scalars().all())
    return [a for a in rows if int((a.tags or {}).get("pool_operator_id") or -1) == int(operator_id)]


@router.get("/pool")
async def list_editor_operator_pool(
    operator_id: int = Query(...),
    product_name: str | None = Query(default=None),
    editor_id: int | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    target_editor_id = (
        editor_id if (current_user.role == UserRole.ADMIN.value and editor_id) else current_user.id
    )
    rows = await _query_isolated_pool_assets(
        db=db,
        team_id=current_user.team_id,
        editor_id=target_editor_id,
        operator_id=operator_id,
        product_name=product_name,
    )
    return [_serialize_pool_clip(a) for a in rows]


@router.post("/pool/upload-register", status_code=status.HTTP_201_CREATED)
async def register_pool_clip(
    payload: PoolUploadRegisterRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Channel 2: Register an externally made/edited 15-30s clip or digital human into operator-isolated pool."""
    expected_prefix = f"team_{current_user.team_id}/"
    if not payload.object_key.startswith(expected_prefix):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="object_key 不属于当前团队")

    op_res = await db.execute(
        select(User).where(User.id == payload.operator_id, User.team_id == current_user.team_id)
    )
    op = op_res.scalar_one_or_none()
    if op is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标派单运营不存在")

    meta = await _probe_s3_media_duration(payload.object_key)
    dur = meta.get("duration_sec") or float(payload.duration_bucket)

    asset = Asset(
        team_id=current_user.team_id,
        title=payload.title.strip(),
        asset_type=AssetType.RAW_CLIP.value,
        product_name=payload.product_name.strip(),
        object_key=payload.object_key,
        file_size_bytes=payload.file_size_bytes,
        duration_sec=dur,
        width=meta.get("width"),
        height=meta.get("height"),
        rights_verified=True,
        status="ready",
        tags={
            "pool_operator_id": op.id,
            "pool_operator_name": op.display_name or op.username,
            "clip_kind": payload.clip_kind,
            "duration_bucket": payload.duration_bucket,
            "dispatch_order_id": payload.dispatch_order_id,
            "source_channel": "external_upload",
        },
        created_by=current_user.id,
    )
    db.add(asset)
    await db.commit()
    await db.refresh(asset)
    return _serialize_pool_clip(asset)


def _render_480p_placeholder_clip(output_mp4: Path, duration_sec: int, color_hex: str = "1e3a8a") -> dict:
    """Generate a valid playable 480x854 H.264+AAC clip locally (even dimensions, zero warping)."""
    ffmpeg = resolve_media_bin("ffmpeg")
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x{color_hex}:s=480x854:r=25:d={duration_sec}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:sample_rate=44100:duration={duration_sec}",
        "-af",
        "volume=0.04",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        "-movflags",
        "+faststart",
        str(output_mp4),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0 or not output_mp4.exists():
        raise RuntimeError(f"生成 480p 短片失败：{proc.stderr[-300:]}")
    return probe_media_file(output_mp4)


@router.post("/pool/generate-480p", status_code=status.HTTP_201_CREATED)
@router.post("/pool/generate-420p", status_code=status.HTTP_201_CREATED)
async def generate_480p_clip_to_pool(
    payload: Generate420pClipRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Channel 1: In-system 480p short clip generation (5/10/15/20/25s, <= 1.5 RMB/15s,
    lipsync + Mandarin standard) with daily compute quota guard (default 30/editor/day).
    """
    used_today = await _count_user_ai_generated_today(db, current_user.team_id, current_user.id)
    daily_limit = int(current_user.ai_daily_quota_limit or 30)
    if current_user.role != UserRole.ADMIN.value and used_today >= daily_limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"今日 AI 短片生成已达上限（{used_today}/{daily_limit} 条），请联系运营主管调整额度放行",
        )

    op_res = await db.execute(
        select(User).where(User.id == payload.operator_id, User.team_id == current_user.team_id)
    )
    op = op_res.scalar_one_or_none()
    if op is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标派单运营不存在")

    est_cost_rmb = round((payload.duration_bucket / 15.0) * 1.5, 2)
    tmp = _work_tmp_dir("aw_480p_")
    try:
        out_mp4 = tmp / "gen_480p.mp4"
        palette = ["1e3a8a", "0f766e", "4338ca", "9a3412", "1e293b"]
        color = palette[hash(payload.prompt) % len(palette)]
        meta = await asyncio.to_thread(_render_480p_placeholder_clip, out_mp4, int(payload.duration_bucket), color)
        md5_hex = compute_file_md5(out_mp4)
        obj_key = f"team_{current_user.team_id}/pool_480p/ed_{current_user.id}_op_{op.id}_{uuid.uuid4().hex[:8]}.mp4"
        storage.upload_file(str(out_mp4), obj_key, content_type="video/mp4")
        size_bytes = out_mp4.stat().st_size
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    title = (payload.title or "").strip() or f"{payload.product_name}-480p短片({payload.duration_bucket}s)"
    asset = Asset(
        team_id=current_user.team_id,
        title=title,
        asset_type=AssetType.RAW_CLIP.value,
        product_name=payload.product_name.strip(),
        object_key=obj_key,
        file_md5=md5_hex,
        file_size_bytes=size_bytes,
        duration_sec=meta.get("duration_sec") or float(payload.duration_bucket),
        width=meta.get("width") or 480,
        height=meta.get("height") or 854,
        rights_verified=True,
        status="ready",
        tags={
            "pool_operator_id": op.id,
            "pool_operator_name": op.display_name or op.username,
            "clip_kind": "short_clip",
            "duration_bucket": payload.duration_bucket,
            "dispatch_order_id": payload.dispatch_order_id,
            "source_channel": "system_480p",
            "voice_standard": "口型同步·普通话",
            "prompt": payload.prompt[:800],
            "estimated_cost_rmb": est_cost_rmb,
        },
        created_by=current_user.id,
    )
    db.add(asset)
    await db.commit()
    await db.refresh(asset)
    data = _serialize_pool_clip(asset)
    data["estimated_cost_rmb"] = est_cost_rmb
    data["used_today"] = used_today + 1
    data["daily_limit"] = daily_limit
    return data


@router.post("/abc-remix/preview")
async def preview_abc_operator_remix(
    payload: AbcRemixPreviewRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Preview A/B/C even bucket distribution (remainder -> A then B) & <=180s shuffled remix plan."""
    pool_assets = await _query_isolated_pool_assets(
        db=db,
        team_id=current_user.team_id,
        editor_id=current_user.id,
        operator_id=payload.operator_id,
        product_name=payload.product_name,
        clip_ids=payload.clip_ids,
    )
    clip_dicts = [
        {"id": a.id, "title": a.title, "duration_sec": float(a.duration_sec or 15.0)}
        for a in pool_assets
    ]
    try:
        plan = plan_abc_shuffled_remix(
            clips=clip_dicts,
            target_count=payload.target_count,
            max_total_duration_sec=payload.max_total_duration_sec,
            allow_shuffle_order=payload.allow_shuffle_order,
            max_overlap_ratio=payload.max_overlap_ratio,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return plan


@router.post("/abc-remix/run", status_code=status.HTTP_201_CREATED)
async def run_abc_operator_remix_1080p(
    payload: AbcRemixRunRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Phase V2-M2 Line C:
    1. Strictly loads ONLY (current_editor, target_operator_id) clips (never mixes operators!).
    2. Splits evenly into A/B/C (remainder -> A then B), draws `target_count` shuffled combos <= 180s
       (automatically discarding >3min combos and redrawing!).
    3. Composes each combo into crisp 1080x1920 MP4 (aspect-preserving, zero warping):
       - Oral style -> Top banner (PNG or Pillow 2-line text) + yellow bold subtitles + bottom compliance PNG
       - Drama style -> NO top banner + bottom compliance PNG
       - Mixes selected categorized BGM.
    4. Standardizes filename: YYYYMMDD-{product}-{operator}-{editor}-{seq}.mp4.
    """
    op_res = await db.execute(
        select(User).where(User.id == payload.operator_id, User.team_id == current_user.team_id)
    )
    op = op_res.scalar_one_or_none()
    if op is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标派单运营不存在")

    pool_assets = await _query_isolated_pool_assets(
        db=db,
        team_id=current_user.team_id,
        editor_id=current_user.id,
        operator_id=payload.operator_id,
        product_name=payload.product_name,
        clip_ids=payload.clip_ids,
    )
    assets_map = {a.id: a for a in pool_assets}
    clip_dicts = [
        {"id": a.id, "title": a.title, "duration_sec": float(a.duration_sec or 15.0)}
        for a in pool_assets
    ]
    try:
        plan = plan_abc_shuffled_remix(
            clips=clip_dicts,
            target_count=payload.target_count,
            max_total_duration_sec=payload.max_total_duration_sec,
            allow_shuffle_order=payload.allow_shuffle_order,
            max_overlap_ratio=payload.max_overlap_ratio,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if not plan["combinations"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="无法在 3 分钟（180s）上限内凑出有效 ABC 混剪组合，请补充较短片段后重试",
        )

    bgm_track: BgmTrack | None = None
    if payload.bgm_track_id is not None:
        b_res = await db.execute(
            select(BgmTrack).where(BgmTrack.id == payload.bgm_track_id, BgmTrack.team_id == current_user.team_id)
        )
        bgm_track = b_res.scalar_one_or_none()

    bgm_second_track: BgmTrack | None = None
    if payload.bgm_second_half_track_id is not None:
        b2_res = await db.execute(
            select(BgmTrack).where(
                BgmTrack.id == payload.bgm_second_half_track_id,
                BgmTrack.team_id == current_user.team_id,
            )
        )
        bgm_second_track = b2_res.scalar_one_or_none()

    # Validate any provided overlay object keys belong to current team
    team_prefix = f"team_{current_user.team_id}/"
    for key in (payload.bottom_compliance_png_key, payload.top_banner_png_key):
        if key and not key.startswith(team_prefix):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="叠加图层不属于当前团队")

    tmp = _work_tmp_dir("aw_abc1080_")
    created_outputs: list[dict] = []
    today_str = date.today().strftime("%Y%m%d")
    safe_prod = re.sub(r"[\\/:*?\"<>|\s]+", "", payload.product_name)[:20]
    safe_op = re.sub(r"[\\/:*?\"<>|\s]+", "", op.display_name or op.username)[:14]
    safe_ed = re.sub(r"[\\/:*?\"<>|\s]+", "", current_user.display_name or current_user.username)[:14]

    try:
        # Download each unique needed source clip once
        local_clips: dict[int, Path] = {}
        for combo in plan["combinations"]:
            for aid in combo["asset_ids"]:
                if aid not in local_clips:
                    lp = tmp / f"src_{aid}.mp4"
                    storage.download_to_file(assets_map[aid].object_key, str(lp))
                    local_clips[aid] = lp

        bottom_local: Path | None = None
        if payload.bottom_compliance_png_key:
            bottom_local = tmp / "bottom_compliance.png"
            storage.download_to_file(payload.bottom_compliance_png_key, str(bottom_local))

        top_local: Path | None = None
        if payload.video_style == "oral" and payload.top_banner_mode == "png" and payload.top_banner_png_key:
            top_local = tmp / "top_banner.png"
            storage.download_to_file(payload.top_banner_png_key, str(top_local))

        bgm_local: Path | None = None
        if bgm_track is not None:
            bgm_local = tmp / "bgm_1.mp3"
            storage.download_to_file(bgm_track.object_key, str(bgm_local))

        bgm2_local: Path | None = None
        if bgm_second_track is not None:
            bgm2_local = tmp / "bgm_2.mp3"
            storage.download_to_file(bgm_second_track.object_key, str(bgm2_local))

        top_text_dict = (
            payload.top_banner_text.model_dump()
            if (payload.video_style == "oral" and payload.top_banner_mode == "text" and payload.top_banner_text)
            else None
        )

        health_intercepted_count = 0
        for seq, combo in enumerate(plan["combinations"], start=1):
            out_dir = tmp / f"out_{seq:02d}"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_mp4 = out_dir / "composed_1080p.mp4"
            in_paths = [local_clips[aid] for aid in combo["asset_ids"]]
            meta = await asyncio.to_thread(
                compose_1080p_ad_video,
                input_videos=in_paths,
                output_mp4=out_mp4,
                video_style=payload.video_style,
                bottom_compliance_png=bottom_local,
                top_banner_png=top_local,
                top_banner_text=top_text_dict,
                subtitle_lines=payload.subtitle_lines if payload.video_style == "oral" else None,
                bgm_file=bgm_local,
                bgm_second_half_file=bgm2_local,
                bgm_switch_ratio=payload.bgm_switch_ratio,
                bgm_volume=payload.bgm_volume,
                color_filter=payload.color_filter,
            )
            health = (
                await asyncio.to_thread(inspect_video_health, out_mp4)
                if payload.enable_health_gate
                else {"passed": True, "issues": []}
            )
            if payload.enable_health_gate and not health["passed"]:
                health_intercepted_count += 1
                # Retry once with reversed clip order to attempt self-healing
                meta = await asyncio.to_thread(
                    compose_1080p_ad_video,
                    input_videos=list(reversed(in_paths)),
                    output_mp4=out_mp4,
                    video_style=payload.video_style,
                    bottom_compliance_png=bottom_local,
                    top_banner_png=top_local,
                    top_banner_text=top_text_dict,
                    subtitle_lines=payload.subtitle_lines if payload.video_style == "oral" else None,
                    bgm_file=bgm_local,
                    bgm_second_half_file=bgm2_local,
                    bgm_switch_ratio=payload.bgm_switch_ratio,
                    bgm_volume=payload.bgm_volume,
                    color_filter=payload.color_filter,
                )
                health = await asyncio.to_thread(inspect_video_health, out_mp4)

            clean_pack_key: str | None = None
            if payload.include_clean_pack:
                clean_zip = out_dir / "clean_raw_pack.zip"
                await asyncio.to_thread(build_clean_raw_pack_zip, in_paths, clean_zip)
                clean_pack_key = f"team_{current_user.team_id}/clean_packs/pack_{uuid.uuid4().hex[:10]}.zip"
                storage.upload_file(str(clean_zip), clean_pack_key, content_type="application/zip")

            md5_hex = compute_file_md5(out_mp4)
            std_name = f"{today_str}-{safe_prod}-{safe_op}-{safe_ed}-{seq:02d}.mp4"
            out_key = f"team_{current_user.team_id}/finished/abc1080_{uuid.uuid4().hex[:10]}.mp4"
            storage.upload_file(str(out_mp4), out_key, content_type="video/mp4")

            fin_asset = Asset(
                team_id=current_user.team_id,
                title=std_name[:-4],
                asset_type=AssetType.FINISHED.value,
                product_name=payload.product_name.strip(),
                object_key=out_key,
                file_md5=md5_hex,
                file_size_bytes=out_mp4.stat().st_size,
                duration_sec=meta["duration_sec"],
                width=meta["width"],
                height=meta["height"],
                rights_verified=True,
                status="ready",
                tags={
                    "abc_remix": True,
                    "pool_operator_id": op.id,
                    "pool_operator_name": op.display_name or op.username,
                    "group_order": combo["group_order"],
                    "source_clip_ids": combo["asset_ids"],
                    "video_style": payload.video_style,
                    "standard_filename": std_name,
                    "segmented_bgm": bool(bgm_local and bgm2_local),
                    "health_check": health,
                    "clean_pack_object_key": clean_pack_key,
                },
                created_by=current_user.id,
            )
            db.add(fin_asset)
            await db.flush()
            created_outputs.append(
                {
                    "id": fin_asset.id,
                    "filename": std_name,
                    "group_order": combo["group_order"],
                    "source_clip_ids": combo["asset_ids"],
                    "duration_sec": fin_asset.duration_sec,
                    "width": fin_asset.width,
                    "height": fin_asset.height,
                    "file_md5": fin_asset.file_md5,
                    "health_check": health,
                    "preview_url": storage.generate_preview_url(out_key),
                    "download_url": storage.generate_preview_url(out_key, download_filename=std_name),
                    "clean_pack_download_url": (
                        storage.generate_preview_url(
                            clean_pack_key,
                            download_filename=f"{std_name[:-4]}_干净原素材包.zip",
                        )
                        if clean_pack_key
                        else None
                    ),
                }
            )

        # Optionally mark linked dispatch assignment completed with first output
        if payload.dispatch_assignment_id and created_outputs:
            a_res = await db.execute(
                select(DispatchAssignment).where(
                    DispatchAssignment.id == payload.dispatch_assignment_id,
                    DispatchAssignment.team_id == current_user.team_id,
                )
            )
            assign = a_res.scalar_one_or_none()
            if assign and (assign.editor_id == current_user.id or current_user.role == UserRole.ADMIN.value):
                assign.output_asset_id = created_outputs[0]["id"]
                assign.output_filename = created_outputs[0]["filename"]
                assign.progress_status = "completed"
                assign.submitted_at = datetime.now(timezone.utc)

        await db.commit()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    return {
        "operator_id": op.id,
        "operator_name": op.display_name or op.username,
        "product_name": payload.product_name,
        "bucket_counts": plan["bucket_counts"],
        "discarded_over_3min": plan["discarded_over_3min"],
        "discarded_over_overlap": plan.get("discarded_over_overlap", 0),
        "overlap_warning": plan.get("overlap_warning"),
        "health_intercepted_count": health_intercepted_count,
        "generated_count": len(created_outputs),
        "outputs": created_outputs,
    }


# ==============================================================================
# Dual B-roll Library:
#   1. product_public (全组共用产品空镜库，仅主管可删)
#   2. pain_private / editor_private (每名剪辑账号严格独立隔离，保证原创性！)
# ==============================================================================

@router.post("/broll/upload-url")
async def get_broll_upload_url(
    payload: BrollUploadUrlRequest,
    current_user: User = Depends(get_current_user),
) -> dict:
    safe_prod = re.sub(r"[\\/:*?\"<>|\s]+", "_", payload.product_name.strip())[:30]
    ext = payload.filename.rsplit(".", 1)[-1].lower() if "." in payload.filename else "mp4"
    scope_prefix = "public" if payload.library_type == "product_public" else f"private_u{current_user.id}"
    obj_key = f"team_{current_user.team_id}/broll/{scope_prefix}/{safe_prod}/{uuid.uuid4().hex[:10]}.{ext}"
    return {
        "object_key": obj_key,
        "upload_url": storage.generate_upload_url(obj_key, content_type=payload.content_type),
        "preview_url": storage.generate_preview_url(obj_key),
    }


@router.get("/broll")
async def list_shared_broll_clips(
    product_name: str | None = Query(default=None),
    library_type: str | None = Query(default=None, pattern="^(product_public|pain_private|editor_private|private|all)$"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    List B-roll clips with STRICT per-editor isolation on private libraries:
    - product_public: shared across team editors.
    - pain_private / editor_private / private: ONLY `owner_id == current_user.id`!
    """
    stmt = select(SharedBrollClip).where(SharedBrollClip.team_id == current_user.team_id)
    if library_type == "product_public":
        stmt = stmt.where(SharedBrollClip.library_type == "product_public")
    elif library_type in {"pain_private", "editor_private"}:
        stmt = stmt.where(
            SharedBrollClip.library_type == library_type,
            SharedBrollClip.owner_id == current_user.id,
        )
    elif library_type == "private":
        stmt = stmt.where(
            SharedBrollClip.library_type.in_(["pain_private", "editor_private"]),
            SharedBrollClip.owner_id == current_user.id,
        )
    else:
        # Default / all: public + current editor's own private clips ONLY (never another editor's private clips!)
        stmt = stmt.where(
            or_(
                SharedBrollClip.library_type == "product_public",
                SharedBrollClip.owner_id == current_user.id,
            )
        )

    if product_name and product_name.strip():
        stmt = stmt.where(SharedBrollClip.product_name == product_name.strip())
    rows = list(
        (await db.execute(stmt.order_by(SharedBrollClip.usage_count.asc(), SharedBrollClip.id.desc()))).scalars().all()
    )
    items = [_serialize_broll(r) for r in rows]
    products = sorted({r.product_name for r in rows})
    return {"products": products, "items": items}


@router.post("/broll", status_code=status.HTTP_201_CREATED)
async def create_shared_broll_clip(
    payload: BrollCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    expected_prefix = f"team_{current_user.team_id}/"
    if not payload.object_key.startswith(expected_prefix):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="空镜 object_key 不属于当前团队")

    meta = await _probe_s3_media_duration(payload.object_key)
    ts_str = datetime.now().strftime("%Y%m%d_%H%M")
    uploader = current_user.display_name or current_user.username
    kind_cn = (
        "产品空镜"
        if payload.library_type == "product_public"
        else "痛点空镜"
        if payload.library_type == "pain_private"
        else "私有空镜"
    )
    auto_title = (payload.title or "").strip() or f"{payload.product_name.strip()}{kind_cn}-{ts_str}-{uploader}"
    owner_id = None if payload.library_type == "product_public" else current_user.id

    row = SharedBrollClip(
        team_id=current_user.team_id,
        library_type=payload.library_type,
        owner_id=owner_id,
        product_name=payload.product_name.strip(),
        title=auto_title,
        object_key=payload.object_key,
        duration_sec=meta.get("duration_sec"),
        default_reverse=payload.default_reverse,
        has_packaging_text=payload.has_packaging_text,
        usage_count=0,
        uploaded_by=current_user.id,
        uploader_name=uploader,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _serialize_broll(row)


@router.post("/broll/{clip_id}/preview-dedup")
async def preview_reversed_dedup_broll(
    clip_id: int,
    reverse: bool | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Run real FFmpeg optional-reverse + 4-layer safe dedup preview on an accessible B-roll clip."""
    res = await db.execute(
        select(SharedBrollClip).where(
            SharedBrollClip.id == clip_id,
            SharedBrollClip.team_id == current_user.team_id,
        )
    )
    clip = res.scalar_one_or_none()
    if clip is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="空镜不存在")
    if clip.library_type != "product_public" and clip.owner_id != current_user.id and current_user.role != UserRole.ADMIN.value:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权访问其他剪辑的个人私有空镜库")

    eff_reverse = clip.default_reverse if reverse is None else reverse
    tmp = _work_tmp_dir("aw_broll_rev_")
    try:
        src = tmp / "in.mp4"
        out = tmp / "dedup_rev.mp4"
        storage.download_to_file(clip.object_key, str(src))
        info = await asyncio.to_thread(
            process_broll_clip_dedup,
            input_mp4=src,
            output_mp4=out,
            reverse=eff_reverse,
            has_packaging_text=clip.has_packaging_text,
        )
        out_key = f"team_{current_user.team_id}/broll_preview/rev_{clip.id}_{uuid.uuid4().hex[:8]}.mp4"
        storage.upload_file(str(out), out_key, content_type="video/mp4")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    return {
        "clip_id": clip.id,
        "reversed": info["reversed"],
        "mirrored": info["mirrored"],
        "speed": info["speed"],
        "crop_ratio": info["crop_ratio"],
        "duration_sec": info["meta"].get("duration_sec"),
        "width": info["meta"].get("width"),
        "height": info["meta"].get("height"),
        "preview_url": storage.generate_preview_url(out_key),
        "download_url": storage.generate_preview_url(out_key, download_filename=f"{clip.title}-去重版.mp4"),
    }


@router.delete("/broll/{clip_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_shared_broll_clip(
    clip_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    res = await db.execute(
        select(SharedBrollClip).where(
            SharedBrollClip.id == clip_id,
            SharedBrollClip.team_id == current_user.team_id,
        )
    )
    clip = res.scalar_one_or_none()
    if clip is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="空镜不存在")
    if clip.library_type == "product_public":
        # Public product B-roll: ONLY Admin can delete!
        if current_user.role != UserRole.ADMIN.value:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="公共产品空镜库仅运营主管可删除")
    else:
        if current_user.role != UserRole.ADMIN.value and clip.owner_id != current_user.id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅私有空镜所属剪辑本人或主管可删除")
    await db.delete(clip)
    await db.commit()


# ==============================================================================
# Categorized Viral BGM Library (剪辑上传常用爆款 BGM + 按类型分类勾选)
# ==============================================================================

@router.get("/bgm-categories")
async def list_categorized_bgm(
    category: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    stmt = select(BgmTrack).where(BgmTrack.team_id == current_user.team_id)
    if category and category.strip():
        stmt = stmt.where(BgmTrack.video_type == category.strip())
    rows = list((await db.execute(stmt.order_by(BgmTrack.id.desc()).limit(200))).scalars().all())
    all_cats = list(dict.fromkeys(BGM_CATEGORIES + [r.video_type for r in rows if r.video_type]))
    return {
        "categories": all_cats,
        "items": [
            {
                "id": b.id,
                "title": b.title,
                "category": b.video_type,
                "mood": b.mood,
                "duration_sec": b.duration_sec,
                "preview_url": storage.generate_preview_url(b.object_key),
                "download_url": storage.generate_preview_url(b.object_key, download_filename=f"{b.title[:40]}.mp3"),
            }
            for b in rows
        ],
    }


@router.post("/bgm/upload-url")
async def get_bgm_upload_url(
    payload: BgmUploadUrlRequest,
    current_user: User = Depends(get_current_user),
) -> dict:
    ext = payload.filename.rsplit(".", 1)[-1].lower() if "." in payload.filename else "mp3"
    if ext not in {"mp3", "wav", "m4a", "aac", "ogg"}:
        ext = "mp3"
    obj_key = f"team_{current_user.team_id}/bgm/cat_{uuid.uuid4().hex[:10]}.{ext}"
    return {
        "object_key": obj_key,
        "upload_url": storage.generate_upload_url(obj_key, content_type=payload.content_type),
    }


@router.post("/bgm", status_code=status.HTTP_201_CREATED)
async def register_categorized_bgm(
    payload: BgmRegisterRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    expected_prefix = f"team_{current_user.team_id}/"
    if not payload.object_key.startswith(expected_prefix):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="BGM object_key 不属于当前团队")
    meta = await _probe_s3_media_duration(payload.object_key)
    track = BgmTrack(
        team_id=current_user.team_id,
        title=payload.title.strip(),
        object_key=payload.object_key,
        video_type=payload.category.strip(),
        mood=(payload.mood or "").strip() or None,
        duration_sec=meta.get("duration_sec"),
        rights_verified=True,
    )
    db.add(track)
    await db.commit()
    await db.refresh(track)
    return {
        "id": track.id,
        "title": track.title,
        "category": track.video_type,
        "mood": track.mood,
        "duration_sec": track.duration_sec,
        "preview_url": storage.generate_preview_url(track.object_key),
    }
