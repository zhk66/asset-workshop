import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import require_roles
from app.core.storage import storage
from app.models.asset import Framework
from app.models.auth import User, UserRole
from app.models.production import Script
from app.services.script_engine import (
    build_srt_and_audio_segments,
    estimate_speech_duration_sec,
    generate_structured_script_text,
    run_two_layer_risk_rewrite,
)

router = APIRouter(prefix="/scripts", tags=["scripts"])


class ScriptGenerateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    product_name: str = Field(min_length=1, max_length=120)
    selling_points: str = Field(default="", max_length=1000)
    target_audience: str = Field(default="", max_length=200)
    source_asset_id: int | None = None
    framework_id: int | None = None
    target_duration_sec: int = Field(default=135, ge=100, le=180)
    custom_raw_text: str | None = None


class ScriptUpdateRequest(BaseModel):
    title: str | None = None
    raw_text: str | None = None
    rewritten_text: str | None = None


def _serialize_script(s: Script) -> dict:
    active_text = s.rewritten_text or s.raw_text
    return {
        "id": s.id,
        "title": s.title,
        "source_asset_id": s.source_asset_id,
        "framework_id": s.framework_id,
        "raw_text": s.raw_text,
        "rewritten_text": s.rewritten_text,
        "risk_hits": s.risk_hits_json,
        "estimated_duration_sec": estimate_speech_duration_sec(active_text),
        "tts_audio_key": s.tts_audio_key,
        "subtitle_srt_key": s.subtitle_srt_key,
        "subtitle_srt_url": storage.generate_preview_url(s.subtitle_srt_key) if s.subtitle_srt_key else None,
        "status": s.status,
        "created_at": s.created_at,
    }


@router.get("")
async def list_scripts(
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    res = await db.execute(
        select(Script)
        .where(Script.team_id == current_user.team_id)
        .order_by(Script.created_at.desc(), Script.id.desc())
        .limit(50)
    )
    return [_serialize_script(s) for s in res.scalars().all()]


@router.post("/generate", status_code=status.HTTP_201_CREATED)
async def generate_script(
    payload: ScriptGenerateRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    fw: Framework | None = None
    if payload.framework_id is not None:
        fw_res = await db.execute(
            select(Framework).where(
                Framework.id == payload.framework_id,
                Framework.team_id == current_user.team_id,
            )
        )
        fw = fw_res.scalar_one_or_none()
        if fw is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="所选框架不存在")

    if payload.custom_raw_text:
        raw_text = payload.custom_raw_text
        segments = []
    else:
        raw_text, segments = generate_structured_script_text(
            product_name=payload.product_name,
            selling_points=payload.selling_points,
            target_audience=payload.target_audience,
            framework=fw,
            target_duration_sec=payload.target_duration_sec,
        )

    risk_report = await run_two_layer_risk_rewrite(db, current_user.team_id, raw_text)

    script = Script(
        team_id=current_user.team_id,
        title=payload.title,
        source_asset_id=payload.source_asset_id,
        framework_id=payload.framework_id,
        raw_text=raw_text,
        rewritten_text=risk_report["rewritten_text"],
        risk_hits_json=risk_report["hits"],
        status="risk_checked",
        created_by=current_user.id,
    )
    db.add(script)
    await db.commit()
    await db.refresh(script)

    data = _serialize_script(script)
    data["segments"] = segments
    data["duration_ok"] = risk_report["duration_ok"]
    data["duration_warning"] = risk_report["duration_warning"]
    return data


@router.patch("/{script_id}")
async def update_script(
    script_id: int,
    payload: ScriptUpdateRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(Script).where(Script.id == script_id, Script.team_id == current_user.team_id)
    )
    script = res.scalar_one_or_none()
    if script is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="脚本不存在")

    if payload.title is not None:
        script.title = payload.title
    if payload.raw_text is not None:
        script.raw_text = payload.raw_text
    if payload.rewritten_text is not None:
        script.rewritten_text = payload.rewritten_text
    await db.commit()
    await db.refresh(script)
    return _serialize_script(script)


@router.post("/{script_id}/risk-check")
async def risk_check_script(
    script_id: int,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(Script).where(Script.id == script_id, Script.team_id == current_user.team_id)
    )
    script = res.scalar_one_or_none()
    if script is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="脚本不存在")

    report = await run_two_layer_risk_rewrite(db, current_user.team_id, script.raw_text)
    script.rewritten_text = report["rewritten_text"]
    script.risk_hits_json = report["hits"]
    script.status = "risk_checked"
    await db.commit()
    await db.refresh(script)

    data = _serialize_script(script)
    data["duration_ok"] = report["duration_ok"]
    data["duration_warning"] = report["duration_warning"]
    return data


@router.post("/{script_id}/synthesize-audio")
async def synthesize_script_audio_and_srt(
    script_id: int,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Generate Master Audio + synchronized SRT subtitles + natural-sentence timeline slices
    for frame-accurate multi-scene lip-sync rendering.
    """
    res = await db.execute(
        select(Script).where(Script.id == script_id, Script.team_id == current_user.team_id)
    )
    script = res.scalar_one_or_none()
    if script is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="脚本不存在")

    text_to_use = script.rewritten_text or script.raw_text
    srt_content, audio_segments, total_sec = build_srt_and_audio_segments(text_to_use)
    if not srt_content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="脚本正文为空，无法生成音轨与字幕")

    srt_key = f"team_{current_user.team_id}/audio/script_{script.id}_{uuid.uuid4().hex[:8]}.srt"
    audio_key = f"team_{current_user.team_id}/audio/script_{script.id}_{uuid.uuid4().hex[:8]}.wav"

    storage.put_bytes(srt_key, srt_content.encode("utf-8"), content_type="text/plain; charset=utf-8")
    # Placeholder master audio header in mock mode until TTS API key is configured
    storage.put_bytes(audio_key, b"MOCK_MASTER_AUDIO_PLACEHOLDER", content_type="audio/wav")

    script.subtitle_srt_key = srt_key
    script.tts_audio_key = audio_key
    script.status = "audio_ready"
    await db.commit()
    await db.refresh(script)

    return {
        "script": _serialize_script(script),
        "total_duration_sec": total_sec,
        "duration_within_guard": 100.0 <= total_sec <= 180.0,
        "audio_segments": audio_segments,
        "srt_preview": srt_content[:1200],
    }
