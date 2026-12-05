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
from app.services.compliance_guardrails import load_guardrails_summary_for_prompt
from app.services.llm_client import chat_text, is_live_llm_enabled, synthesize_speech_wav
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
        "tts_audio_url": storage.generate_preview_url(s.tts_audio_key) if s.tts_audio_key else None,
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

    llm_model_used = "mock:template"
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
        if is_live_llm_enabled():
            guardrails = await load_guardrails_summary_for_prompt(db, current_user.team_id, top_n=5)
            target_chars = int(payload.target_duration_sec * 4.0)
            sys_s = (
                "你是大健康与电商短视频金牌口播编导。请输出适合 100s–180s 口播的 7 段（01–07）完整带货口播脚本，"
                "自然流畅有转化力，严禁出现“根治/治愈/绝对有效/20年顽固/深圳一女子”等腾讯广告违规词。"
            )
            usr_s = (
                f"产品：{payload.product_name}\n卖点：{payload.selling_points or '温和好用、日常便捷'}\n"
                f"人群：{payload.target_audience or '有日常养护需求的用户'}\n"
                f"参考框架：{fw.slots_definition if fw else '01痛点 02危害 03方案 04对比 05演示 06体验背书 07促单'}\n"
                f"目标字数：约 {target_chars} 字（务必在 420–680 字之间以保证 100s–180s 口播时长）。\n"
                f"必须避开的合规红线：{'；'.join(guardrails[:4])}"
            )
            live_text, meta = await chat_text(sys_s, usr_s, temperature=0.5, max_tokens=1500)
            if live_text and len(live_text) >= 200:
                raw_text = live_text
                llm_model_used = f"dashscope:{meta.get('model', 'qwen-plus')}"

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
    data["llm_model_used"] = llm_model_used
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

    tts_bytes, tts_meta = await synthesize_speech_wav(text_to_use)
    if tts_bytes:
        storage.put_bytes(audio_key, tts_bytes, content_type="audio/wav")
        tts_provider_used = f"dashscope:{tts_meta.get('model', 'qwen3-tts-flash')}"
    else:
        storage.put_bytes(audio_key, b"MOCK_MASTER_AUDIO_PLACEHOLDER", content_type="audio/wav")
        tts_provider_used = "mock:placeholder"

    script.subtitle_srt_key = srt_key
    script.tts_audio_key = audio_key
    script.status = "audio_ready"
    await db.commit()
    await db.refresh(script)

    return {
        "script": _serialize_script(script),
        "tts_provider_used": tts_provider_used,
        "tts_meta": tts_meta,
        "total_duration_sec": total_sec,
        "duration_within_guard": 100.0 <= total_sec <= 180.0,
        "audio_segments": audio_segments,
        "srt_preview": srt_content[:1200],
    }
