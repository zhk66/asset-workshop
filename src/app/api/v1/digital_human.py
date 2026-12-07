import asyncio
from datetime import date
from pathlib import Path
import re
import shutil
import tempfile
from typing import Literal
import uuid
import zipfile

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.core.storage import storage
from app.models.asset import Asset, AssetType, BgmTrack
from app.models.auth import User, UserRole
from app.models.workflow_v2 import AvatarProfile, SharedBrollClip
from app.services.digital_human_engine import (
    build_tight_oral_voiceover_wav,
    compose_digital_human_oral_video,
    estimate_oral_duration_sec,
    plan_broll_insertions,
    split_script_into_sentences,
)
from app.services.media_ffmpeg import compute_file_md5, probe_media_file

router = APIRouter(prefix="/studio/digital-human", tags=["digital-human-line-b"])

MAX_AVATARS_PER_BATCH = 5
WARN_DURATION_SEC = 80.0  # > 1 min 20s yellow strong warning (allows generation!)


class ProfileUploadUrlRequest(BaseModel):
    profile_type: Literal["avatar_video", "voice_sample"] = "avatar_video"
    filename: str = Field(min_length=1, max_length=200)
    content_type: str = Field(default="video/mp4", max_length=100)


class ProfileCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    profile_type: Literal["avatar_video", "voice_sample"] = "avatar_video"
    object_key: str = Field(min_length=3, max_length=512)
    gender: str | None = Field(default=None, max_length=16)
    style_tag: str | None = Field(default=None, max_length=64)


class ManualBrollSlotInput(BaseModel):
    start_sec: float = Field(ge=0.0)
    duration_sec: float = Field(default=4.0, ge=1.0, le=5.0)
    broll_clip_id: int
    kind: Literal["product", "pain"] = "product"


class PreviewBrollPlanRequest(BaseModel):
    product_name: str = Field(min_length=1, max_length=128)
    script_text: str = Field(min_length=2, max_length=5000)
    speech_rate: float = Field(default=1.08, ge=0.75, le=1.45)
    clip_duration_sec: float = Field(default=4.0, ge=3.0, le=5.0)


class TopBannerTextInput(BaseModel):
    badge: str = Field(default="正品保障", max_length=24)
    line1: str = Field(min_length=1, max_length=48)
    line2: str = Field(default="", max_length=64)


class DigitalHumanBatchRequest(BaseModel):
    operator_id: int
    product_name: str = Field(min_length=1, max_length=128)
    avatar_profile_ids: list[int] = Field(min_length=1, max_length=10)
    voice_profile_id: int | None = None
    text_mode: Literal["shared", "per_avatar"] = "shared"
    shared_script_text: str = Field(default="", max_length=5000)
    per_avatar_scripts: list[str] = Field(default_factory=list)
    speech_rate: float = Field(default=1.08, ge=0.75, le=1.45)
    trim_breath_pauses: bool = True
    broll_mode: Literal["auto", "manual", "none"] = "auto"
    broll_clip_duration_sec: float = Field(default=4.0, ge=3.0, le=5.0)
    manual_broll_slots: list[ManualBrollSlotInput] = Field(default_factory=list)
    bottom_compliance_png_key: str | None = None
    top_banner_mode: Literal["none", "png", "text"] = "text"
    top_banner_png_key: str | None = None
    top_banner_text: TopBannerTextInput | None = None
    bgm_track_id: int | None = None
    bgm_second_half_track_id: int | None = None
    bgm_switch_ratio: float = Field(default=0.5, ge=0.2, le=0.8)
    bgm_volume: float = Field(default=0.16, ge=0.05, le=0.8)
    color_filter: Literal["none", "warm_clean", "cool_sharp", "vivid_ad"] = "warm_clean"
    enable_health_gate: bool = True
    include_clean_pack: bool = True
    use_live_tts: bool = True


class BatchDownloadZipRequest(BaseModel):
    asset_ids: list[int] = Field(min_length=1, max_length=50)
    zip_name: str | None = Field(default=None, max_length=80)


def _tmp_dir(prefix: str) -> Path:
    root = Path(r"D:\AGY_Work\tmp_media")
    root.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=str(root)))


def _serialize_profile(p: AvatarProfile) -> dict:
    return {
        "id": p.id,
        "name": p.name,
        "profile_type": p.profile_type,
        "object_key": p.object_key,
        "duration_sec": p.duration_sec,
        "gender": p.gender,
        "style_tag": p.style_tag,
        "uploaded_by": p.uploaded_by,
        "preview_url": storage.generate_preview_url(p.object_key),
        "created_at": p.created_at,
    }


@router.get("/profiles")
async def list_avatar_and_voice_profiles(
    profile_type: str | None = Query(default=None, pattern="^(avatar_video|voice_sample)$"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Phase 1: all editors share digital human base videos & cloned voice samples (uploaded_by retained for future isolation)."""
    stmt = select(AvatarProfile).where(AvatarProfile.team_id == current_user.team_id)
    if profile_type:
        stmt = stmt.where(AvatarProfile.profile_type == profile_type)
    rows = (await db.execute(stmt.order_by(AvatarProfile.id.desc()))).scalars().all()
    return [_serialize_profile(p) for p in rows]


@router.post("/profiles/upload-url")
async def get_profile_upload_url(
    payload: ProfileUploadUrlRequest,
    current_user: User = Depends(get_current_user),
) -> dict:
    ext = payload.filename.rsplit(".", 1)[-1].lower() if "." in payload.filename else (
        "mp4" if payload.profile_type == "avatar_video" else "wav"
    )
    obj_key = f"team_{current_user.team_id}/digital_human/{payload.profile_type}/{uuid.uuid4().hex[:10]}.{ext}"
    return {
        "object_key": obj_key,
        "upload_url": storage.generate_upload_url(obj_key, content_type=payload.content_type),
        "preview_url": storage.generate_preview_url(obj_key),
    }


@router.post("/profiles", status_code=status.HTTP_201_CREATED)
async def create_avatar_or_voice_profile(
    payload: ProfileCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    expected_prefix = f"team_{current_user.team_id}/"
    if not payload.object_key.startswith(expected_prefix):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="object_key 不属于当前团队")

    dur: float | None = None
    tmp = _tmp_dir("aw_dh_probe_")
    try:
        local = tmp / "media.bin"
        storage.download_to_file(payload.object_key, str(local))
        meta = await asyncio.to_thread(probe_media_file, local)
        dur = meta.get("duration_sec")
    except Exception:
        dur = None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    row = AvatarProfile(
        team_id=current_user.team_id,
        name=payload.name.strip(),
        profile_type=payload.profile_type,
        object_key=payload.object_key,
        duration_sec=dur,
        gender=(payload.gender or "").strip() or None,
        style_tag=(payload.style_tag or "").strip() or None,
        uploaded_by=current_user.id,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _serialize_profile(row)


@router.delete("/profiles/{profile_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_profile(
    profile_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    res = await db.execute(
        select(AvatarProfile).where(
            AvatarProfile.id == profile_id,
            AvatarProfile.team_id == current_user.team_id,
        )
    )
    row = res.scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="数字人/音色档案不存在")
    if current_user.role != UserRole.ADMIN.value and row.uploaded_by != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅上传者本人或主管可删除")
    await db.delete(row)
    await db.commit()


async def _load_accessible_dual_brolls(
    db: AsyncSession,
    team_id: int,
    editor_id: int,
    product_name: str,
) -> tuple[list[SharedBrollClip], list[SharedBrollClip]]:
    """
    Load ONLY:
      - Public Product B-roll (`product_public`) matching product_name
      - Current editor's STRICTLY ISOLATED Private Pain/Editor B-roll (`owner_id == editor_id`)!
    """
    res = await db.execute(
        select(SharedBrollClip)
        .where(
            SharedBrollClip.team_id == team_id,
            SharedBrollClip.product_name == product_name.strip(),
            or_(
                SharedBrollClip.library_type == "product_public",
                SharedBrollClip.owner_id == editor_id,
            ),
        )
        .order_by(SharedBrollClip.usage_count.asc(), SharedBrollClip.id.desc())
    )
    rows = list(res.scalars().all())
    product_brolls = [r for r in rows if r.library_type == "product_public"]
    pain_brolls = [r for r in rows if r.library_type != "product_public" and r.owner_id == editor_id]
    return product_brolls, pain_brolls


@router.post("/preview-broll-plan")
async def preview_digital_human_broll_plan(
    payload: PreviewBrollPlanRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Preview Option-A auto-matched Product & Pain B-roll timeline + >80s duration warning."""
    est_dur = estimate_oral_duration_sec(payload.script_text, payload.speech_rate)
    product_brolls, pain_brolls = await _load_accessible_dual_brolls(
        db=db, team_id=current_user.team_id, editor_id=current_user.id, product_name=payload.product_name
    )
    slots = plan_broll_insertions(
        script_text=payload.script_text,
        total_audio_sec=est_dur,
        product_brolls=[{"id": b.id, "title": b.title, "library_type": b.library_type} for b in product_brolls],
        pain_brolls=[{"id": b.id, "title": b.title, "library_type": b.library_type} for b in pain_brolls],
        mode="auto",
        clip_duration_sec=payload.clip_duration_sec,
    )
    return {
        "estimated_duration_sec": est_dur,
        "exceeds_80s_warning": est_dur > WARN_DURATION_SEC,
        "duration_warning": (
            f"预估口播时长 {est_dur}s 超过 1 分 20 秒（80s）建议精简文案，系统仍允许生成"
            if est_dur > WARN_DURATION_SEC
            else None
        ),
        "available_product_brolls": [{"id": b.id, "title": b.title} for b in product_brolls],
        "available_pain_brolls": [{"id": b.id, "title": b.title} for b in pain_brolls],
        "planned_slots": slots,
    }


@router.post("/batch-generate", status_code=status.HTTP_201_CREATED)
async def batch_generate_digital_human_oral(
    payload: DigitalHumanBatchRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Phase V2-M3 Line B Digital Human Batch Production:
      - Enforces hard cap of <= 5 digital humans per submission!
      - Supports 'shared' (1 shared script + 1 shared tight cloned voiceover track across N avatars ->
        same audio different visuals!) OR 'per_avatar' (independent script per avatar).
      - Automatically trims breath pauses + applies default speech rate.
      - Inserts Product B-roll (public) + Pain B-roll (editor's strictly isolated private library) in Option A/B.
      - Emits yellow >80s warning without blocking generation.
      - Saves outputs into (current_editor, operator_id) isolated pool (`clip_kind = 'digital_human'`).
    """
    unique_avatar_ids = list(dict.fromkeys(payload.avatar_profile_ids))
    if len(unique_avatar_ids) > MAX_AVATARS_PER_BATCH:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"单次提交数字人数量上限为 {MAX_AVATARS_PER_BATCH} 条（当前选了 {len(unique_avatar_ids)} 条），防止排队卡顿",
        )

    op_res = await db.execute(
        select(User).where(User.id == payload.operator_id, User.team_id == current_user.team_id)
    )
    op = op_res.scalar_one_or_none()
    if op is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标派单运营不存在")

    av_res = await db.execute(
        select(AvatarProfile).where(
            AvatarProfile.team_id == current_user.team_id,
            AvatarProfile.profile_type == "avatar_video",
            AvatarProfile.id.in_(unique_avatar_ids),
        )
    )
    av_map = {a.id: a for a in av_res.scalars().all()}
    missing = [aid for aid in unique_avatar_ids if aid not in av_map]
    if missing:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"数字人底板不存在：{missing}")

    # Resolve scripts per avatar
    scripts_per_avatar: list[str] = []
    if payload.text_mode == "shared":
        txt = payload.shared_script_text.strip()
        if not txt:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="共用文案模式下请填写口播总文案")
        scripts_per_avatar = [txt for _ in unique_avatar_ids]
    else:
        if len(payload.per_avatar_scripts) < len(unique_avatar_ids):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="独立文案模式下请为每个选中的数字人填写对应口播文案",
            )
        for i in range(len(unique_avatar_ids)):
            st = (payload.per_avatar_scripts[i] or "").strip()
            if not st:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"第 {i + 1} 个数字人文案不能为空")
            scripts_per_avatar.append(st)

    # Validate overlay keys belong to current team
    team_prefix = f"team_{current_user.team_id}/"
    for key in (payload.bottom_compliance_png_key, payload.top_banner_png_key):
        if key and not key.startswith(team_prefix):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="叠加图层不属于当前团队")

    product_brolls, pain_brolls = await _load_accessible_dual_brolls(
        db=db, team_id=current_user.team_id, editor_id=current_user.id, product_name=payload.product_name
    )
    all_broll_map = {b.id: b for b in (product_brolls + pain_brolls)}

    # Validate manual B-roll slots don't reference another editor's private clips
    if payload.broll_mode == "manual":
        for slot in payload.manual_broll_slots:
            if slot.broll_clip_id not in all_broll_map:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"空镜 #{slot.broll_clip_id} 不存在或属于其他剪辑的私有空镜库",
                )

    bgm_track: BgmTrack | None = None
    if payload.bgm_track_id is not None:
        bgm_track = (
            await db.execute(
                select(BgmTrack).where(BgmTrack.id == payload.bgm_track_id, BgmTrack.team_id == current_user.team_id)
            )
        ).scalar_one_or_none()
    bgm2_track: BgmTrack | None = None
    if payload.bgm_second_half_track_id is not None:
        bgm2_track = (
            await db.execute(
                select(BgmTrack).where(
                    BgmTrack.id == payload.bgm_second_half_track_id,
                    BgmTrack.team_id == current_user.team_id,
                )
            )
        ).scalar_one_or_none()

    tmp = _tmp_dir("aw_dh_batch_")
    outputs: list[dict] = []
    warnings: list[str] = []
    used_broll_ids: set[int] = set()
    today_str = date.today().strftime("%Y%m%d")
    safe_prod = re.sub(r"[\\/:*?\"<>|\s]+", "", payload.product_name)[:20]
    safe_ed = re.sub(r"[\\/:*?\"<>|\s]+", "", current_user.display_name or current_user.username)[:14]

    try:
        bottom_local: Path | None = None
        if payload.bottom_compliance_png_key:
            bottom_local = tmp / "bottom.png"
            storage.download_to_file(payload.bottom_compliance_png_key, str(bottom_local))

        top_local: Path | None = None
        if payload.top_banner_mode == "png" and payload.top_banner_png_key:
            top_local = tmp / "top.png"
            storage.download_to_file(payload.top_banner_png_key, str(top_local))

        bgm_local: Path | None = None
        if bgm_track:
            bgm_local = tmp / "bgm1.mp3"
            storage.download_to_file(bgm_track.object_key, str(bgm_local))
        bgm2_local: Path | None = None
        if bgm2_track:
            bgm2_local = tmp / "bgm2.mp3"
            storage.download_to_file(bgm2_track.object_key, str(bgm2_local))

        top_text_dict = (
            payload.top_banner_text.model_dump()
            if (payload.top_banner_mode == "text" and payload.top_banner_text)
            else None
        )

        # Shared tight voiceover synthesized ONCE when text_mode == 'shared' (same audio, N different visuals!)
        shared_vo_wav: Path | None = None
        shared_vo_info: dict | None = None
        if payload.text_mode == "shared":
            shared_vo_wav = tmp / "shared_voiceover.wav"
            shared_vo_info = await build_tight_oral_voiceover_wav(
                script_text=scripts_per_avatar[0],
                output_wav=shared_vo_wav,
                speech_rate=payload.speech_rate,
                trim_breath_pauses=payload.trim_breath_pauses,
                use_live_tts=payload.use_live_tts,
            )

        # Cache downloaded B-roll local files
        local_broll_cache: dict[int, tuple[Path, bool, bool]] = {}

        for idx, av_id in enumerate(unique_avatar_ids, start=1):
            av = av_map[av_id]
            script = scripts_per_avatar[idx - 1]
            item_dir = tmp / f"avatar_{idx:02d}"
            item_dir.mkdir(parents=True, exist_ok=True)

            if payload.text_mode == "shared" and shared_vo_wav is not None and shared_vo_info is not None:
                vo_wav = shared_vo_wav
                vo_info = shared_vo_info
            else:
                vo_wav = item_dir / "voiceover.wav"
                vo_info = await build_tight_oral_voiceover_wav(
                    script_text=script,
                    output_wav=vo_wav,
                    speech_rate=payload.speech_rate,
                    trim_breath_pauses=payload.trim_breath_pauses,
                    use_live_tts=payload.use_live_tts,
                )

            actual_dur = float(vo_info.get("duration_sec") or 0.0)
            est_dur = estimate_oral_duration_sec(script, payload.speech_rate)
            exceeds_80 = actual_dur > WARN_DURATION_SEC or est_dur > WARN_DURATION_SEC
            if exceeds_80:
                warnings.append(
                    f"第 {idx} 条（{av.name}）预估/实测时长超 80 秒（1分20秒），已按强提醒放行生成"
                )

            # Plan B-roll slots (rotate starting offset across avatars in shared mode for visual variety!)
            slots: list[dict] = []
            if payload.broll_mode != "none":
                rot_prod = product_brolls[(idx - 1) % len(product_brolls) :] + product_brolls[: (idx - 1) % len(product_brolls)] if product_brolls else []
                rot_pain = pain_brolls[(idx - 1) % len(pain_brolls) :] + pain_brolls[: (idx - 1) % len(pain_brolls)] if pain_brolls else []
                slots = plan_broll_insertions(
                    script_text=script,
                    total_audio_sec=actual_dur,
                    product_brolls=[{"id": b.id, "title": b.title, "library_type": b.library_type} for b in rot_prod],
                    pain_brolls=[{"id": b.id, "title": b.title, "library_type": b.library_type} for b in rot_pain],
                    mode=payload.broll_mode,
                    manual_slots=[s.model_dump() for s in payload.manual_broll_slots] if payload.broll_mode == "manual" else None,
                    clip_duration_sec=payload.broll_clip_duration_sec,
                )

            for s in slots:
                bid = int(s["broll_clip_id"])
                used_broll_ids.add(bid)
                if bid not in local_broll_cache and bid in all_broll_map:
                    b_obj = all_broll_map[bid]
                    b_loc = tmp / f"broll_{bid}.mp4"
                    storage.download_to_file(b_obj.object_key, str(b_loc))
                    local_broll_cache[bid] = (b_loc, b_obj.default_reverse, b_obj.has_packaging_text)

            av_local = item_dir / "avatar_src.mp4"
            storage.download_to_file(av.object_key, str(av_local))

            out_mp4 = item_dir / "dh_oral_1080p.mp4"
            res_info = await asyncio.to_thread(
                compose_digital_human_oral_video,
                avatar_video=av_local,
                voiceover_wav=vo_wav,
                broll_slots=slots,
                broll_files_map=local_broll_cache,
                output_mp4=out_mp4,
                bottom_compliance_png=bottom_local,
                top_banner_png=top_local,
                top_banner_text=top_text_dict,
                subtitle_lines=split_script_into_sentences(script),
                bgm_file=bgm_local,
                bgm_second_half_file=bgm2_local,
                bgm_switch_ratio=payload.bgm_switch_ratio,
                bgm_volume=payload.bgm_volume,
                color_filter=payload.color_filter,
                enable_health_gate=payload.enable_health_gate,
                include_clean_pack=payload.include_clean_pack,
            )

            md5_hex = compute_file_md5(out_mp4)
            safe_av = re.sub(r"[\\/:*?\"<>|\s]+", "", av.name)[:14]
            std_name = f"DH-{safe_prod}-{safe_av}-{today_str}-{safe_ed}-{idx:02d}.mp4"
            out_key = f"team_{current_user.team_id}/finished/dh_{uuid.uuid4().hex[:10]}.mp4"
            storage.upload_file(str(out_mp4), out_key, content_type="video/mp4")

            clean_pack_key: str | None = None
            if res_info.get("clean_pack_zip") and Path(res_info["clean_pack_zip"]).is_file():
                clean_pack_key = f"team_{current_user.team_id}/clean_packs/dh_pack_{uuid.uuid4().hex[:10]}.zip"
                storage.upload_file(str(res_info["clean_pack_zip"]), clean_pack_key, content_type="application/zip")

            meta = res_info["meta"]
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
                    "clip_kind": "digital_human",
                    "pool_operator_id": op.id,
                    "pool_operator_name": op.display_name or op.username,
                    "avatar_profile_id": av.id,
                    "avatar_name": av.name,
                    "text_mode": payload.text_mode,
                    "speech_rate": payload.speech_rate,
                    "breath_pauses_trimmed": payload.trim_breath_pauses,
                    "broll_slots": slots,
                    "health_check": res_info["health_check"],
                    "clean_pack_object_key": clean_pack_key,
                    "standard_filename": std_name,
                },
                created_by=current_user.id,
            )
            db.add(fin_asset)
            await db.flush()
            outputs.append(
                {
                    "id": fin_asset.id,
                    "avatar_id": av.id,
                    "avatar_name": av.name,
                    "filename": std_name,
                    "duration_sec": fin_asset.duration_sec,
                    "width": fin_asset.width,
                    "height": fin_asset.height,
                    "exceeds_80s_warning": exceeds_80,
                    "voice_provider": vo_info["provider"],
                    "broll_slots": slots,
                    "health_check": res_info["health_check"],
                    "preview_url": storage.generate_preview_url(out_key),
                    "download_url": storage.generate_preview_url(out_key, download_filename=std_name),
                    "clean_pack_download_url": (
                        storage.generate_preview_url(
                            clean_pack_key, download_filename=f"{std_name[:-4]}_干净原素材包.zip"
                        )
                        if clean_pack_key
                        else None
                    ),
                }
            )

        for bid in used_broll_ids:
            if bid in all_broll_map:
                all_broll_map[bid].usage_count += 1
                all_broll_map[bid].last_used_by = current_user.id

        await db.commit()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    return {
        "operator_id": op.id,
        "operator_name": op.display_name or op.username,
        "product_name": payload.product_name,
        "text_mode": payload.text_mode,
        "generated_count": len(outputs),
        "warnings": warnings,
        "outputs": outputs,
    }


@router.post("/batch-download-zip")
async def batch_download_selected_outputs_zip(
    payload: BatchDownloadZipRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Package multiple checked finished videos into one ZIP for 1-click batch download."""
    unique_ids = list(dict.fromkeys(payload.asset_ids))
    rows = list(
        (
            await db.execute(
                select(Asset).where(
                    Asset.team_id == current_user.team_id,
                    Asset.id.in_(unique_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到可打包下载的成片")

    tmp = _tmp_dir("aw_batch_zip_")
    try:
        zip_path = tmp / "batch_outputs.zip"
        added = 0
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for idx, a in enumerate(rows, start=1):
                local_f = tmp / f"item_{idx:02d}.mp4"
                try:
                    storage.download_to_file(a.object_key, str(local_f))
                except Exception:
                    continue
                fname = (a.tags or {}).get("standard_filename") or f"{a.title[:50]}.mp4"
                if not fname.lower().endswith(".mp4"):
                    fname += ".mp4"
                zf.write(local_f, arcname=f"{idx:02d}_{fname}")
                added += 1
        if added == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="选中素材文件在存储中不可用")
        zip_filename = (payload.zip_name or "").strip() or f"数字人批量成片_{date.today().strftime('%Y%m%d')}_{added}条.zip"
        if not zip_filename.lower().endswith(".zip"):
            zip_filename += ".zip"
        zip_key = f"team_{current_user.team_id}/batch_zips/dh_{uuid.uuid4().hex[:10]}.zip"
        storage.upload_file(str(zip_path), zip_key, content_type="application/zip")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    return {
        "file_count": added,
        "zip_filename": zip_filename,
        "zip_download_url": storage.generate_preview_url(zip_key, download_filename=zip_filename),
    }
