import asyncio
from datetime import date, datetime, timezone
from pathlib import Path
import re
import tempfile
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.taboos import upsert_dedup_taboo
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import get_current_user, require_roles
from app.core.storage import storage
from app.models.asset import Asset
from app.models.auth import User, UserRole
from app.models.workflow_v2 import (
    ComplianceTaboo,
    DispatchAssignment,
    DispatchOrder,
    OperatorProduct,
)
from app.services.llm_client import (
    chat_json,
    chat_vision_json,
    extract_video_keyframes_b64,
    is_live_llm_enabled,
)
from app.services.media_ffmpeg import run_clip_segment_local
from app.services.notifications import create_and_push_notification

router = APIRouter(prefix="/dispatches", tags=["dispatch-orders"])

OPTIONAL_LINK_DEMAND_TYPES = {"AI待爆开头", "纯文案开头"}

# Exact 13 Feishu Bitable demand_type presets (plus custom allowed)
DEFAULT_DEMAND_TYPES = [
    "按文案框架剪",
    "AI待爆开头",
    "创意开头",
    "1:1复刻",
    "模仿不复刻",
    "纯文案开头",
    "爆款裂变",
    "震撼首发",
    "参考形象克隆",
    "片段",
    "视频落地页",
    "高风险",
    "超级无敌高风险",
]

ANTI_DISTORTION_LOCK = (
    "全程不要字幕。视频比例9:16，写实自然光影，人物面部比例与五指握持姿势自然稳定，"
    "产品包装盒外观、版式、配色与文字严格以参考图为准，严禁产品变形、文字乱码、穿帮、多余手指或画面走形。"
)


class ReversePromptRequest(BaseModel):
    source_asset_id: int
    start_sec: float = Field(default=0.0, ge=0.0)
    end_sec: float = Field(default=15.0, gt=0.5, le=180.0)
    packaging_noun: str = Field(default="药盒", max_length=32)
    unit_noun: str = Field(default="胶囊", max_length=32)
    product_desc: str = Field(default="", max_length=500)
    pain_point: str = Field(default="", max_length=300)
    environment_setting: str = Field(default="", max_length=300)
    extra_instruction: str = Field(default="", max_length=500)


class AdaptPromptsRequest(BaseModel):
    base_prompt: str = Field(min_length=5)
    product_id: int
    count: int = Field(default=3, ge=1, le=12)
    mode: str = Field(default="differentiated", pattern="^(faithful_first|differentiated)$")
    vary_dimensions: list[str] = Field(default_factory=lambda: ["文案表达"])


class DispatchCreateRequest(BaseModel):
    demand_date: date | None = None
    product_id: int | None = None
    project_name: str = Field(min_length=1, max_length=128)
    material_keyword: str | None = Field(default=None, max_length=64)
    video_link: str = Field(default="", max_length=512)
    video_attachment_key: str | None = None
    image_keys: list[str] = Field(default_factory=list)
    demand_type: str = Field(default="按文案框架剪", min_length=1, max_length=64)
    primary_symptom: str | None = Field(default=None, max_length=64)
    script_text: str = Field(default="")
    remark: str | None = None
    priority_stars: int = Field(default=3, ge=1, le=5)
    source_asset_id: int | None = None
    editor_ids: list[int] = Field(min_length=1, max_length=10)


class DispatchUpdateRequest(BaseModel):
    project_name: str | None = Field(default=None, min_length=1, max_length=128)
    material_keyword: str | None = Field(default=None, max_length=64)
    video_link: str | None = Field(default=None, max_length=512)
    video_attachment_key: str | None = None
    image_keys: list[str] | None = None
    demand_type: str | None = Field(default=None, min_length=1, max_length=64)
    primary_symptom: str | None = None
    script_text: str | None = None
    remark: str | None = None
    priority_stars: int | None = Field(default=None, ge=1, le=5)
    editor_ids: list[int] | None = None


class AssignmentSubmitRequest(BaseModel):
    output_asset_id: int | None = None
    note: str | None = None


class AssignmentReviewRequest(BaseModel):
    review_status: str | None = Field(default=None, pattern="^(pending|approved|rework)$")
    review_note: str | None = None
    review_screenshot_keys: list[str] | None = None
    audit_status: str | None = Field(default=None, pattern="^(|passed|rejected|all_passed|half_passed)$")
    audit_reject_reason: str | None = None


class DispatchUploadUrlRequest(BaseModel):
    kind: str = Field(default="image", pattern="^(image|video_attachment|review_screenshot)$")
    filename: str = Field(min_length=1, max_length=200)
    content_type: str = Field(default="image/png", max_length=100)


def _serialize_assignment(a: DispatchAssignment, assets_map: dict[int, Asset]) -> dict:
    out_asset = assets_map.get(a.output_asset_id or -1)
    idle_hours: float | None = None
    is_idle_warning = False
    if a.progress_status == "completed" and a.review_status == "pending" and a.downloaded_at is None and a.submitted_at:
        now_utc = datetime.now(timezone.utc)
        sub_dt = a.submitted_at if a.submitted_at.tzinfo else a.submitted_at.replace(tzinfo=timezone.utc)
        idle_hours = round((now_utc - sub_dt).total_seconds() / 3600.0, 1)
        is_idle_warning = idle_hours >= float(get_settings().idle_warning_hours)
    return {
        "id": a.id,
        "order_id": a.order_id,
        "editor_id": a.editor_id,
        "editor_name": a.editor_name,
        "progress_status": a.progress_status,
        "output_asset_id": a.output_asset_id,
        "output_filename": a.output_filename or (out_asset.title if out_asset else None),
        "output_preview_url": (
            storage.generate_preview_url(out_asset.object_key) if out_asset else None
        ),
        "output_download_url": (
            storage.generate_preview_url(
                out_asset.object_key,
                download_filename=a.output_filename or f"{out_asset.title}.mp4",
            )
            if out_asset
            else None
        ),
        "review_status": a.review_status,
        "review_note": a.review_note,
        "review_screenshot_keys": a.review_screenshot_keys or [],
        "review_screenshot_urls": [storage.generate_preview_url(k) for k in (a.review_screenshot_keys or [])],
        "ai_review_result": a.ai_review_result,
        "audit_status": a.audit_status,
        "audit_reject_reason": a.audit_reject_reason,
        "submitted_at": a.submitted_at,
        "downloaded_at": a.downloaded_at,
        "idle_hours": idle_hours,
        "is_idle_warning": is_idle_warning,
    }


def _serialize_order(
    o: DispatchOrder,
    assignments: list[DispatchAssignment],
    assets_map: dict[int, Asset],
) -> dict:
    serialized_assigns = [_serialize_assignment(a, assets_map) for a in assignments]
    return {
        "id": o.id,
        "group_name": o.group_name,
        "demand_date": o.demand_date.isoformat(),
        "operator_id": o.operator_id,
        "operator_name": o.operator_name,
        "product_id": o.product_id,
        "project_name": o.project_name,
        "material_keyword": o.material_keyword,
        "video_link": o.video_link,
        "video_attachment_key": o.video_attachment_key,
        "video_attachment_url": (
            storage.generate_preview_url(o.video_attachment_key) if o.video_attachment_key else None
        ),
        "image_keys": o.image_keys or [],
        "image_urls": [storage.generate_preview_url(k) for k in (o.image_keys or [])],
        "demand_type": o.demand_type,
        "primary_symptom": o.primary_symptom,
        "script_text": o.script_text,
        "remark": o.remark,
        "priority_stars": o.priority_stars,
        "source_asset_id": o.source_asset_id,
        "has_idle_warning": any(a["is_idle_warning"] for a in serialized_assigns),
        "assignments": serialized_assigns,
        "created_at": o.created_at,
    }


@router.get("/presets")
async def get_dispatch_presets(
    _current_user: User = Depends(get_current_user),
) -> dict:
    return {
        "demand_types": DEFAULT_DEMAND_TYPES,
        "symptoms": ["肥胖", "腰椎", "膝盖", "胃部", "颈椎", "肩周", "睡眠", "血压", "血糖"],
    }


@router.post("/upload-url")
async def get_dispatch_attachment_upload_url(
    payload: DispatchUploadUrlRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
) -> dict:
    ext = payload.filename.rsplit(".", 1)[-1].lower() if "." in payload.filename else "png"
    object_key = f"team_{current_user.team_id}/dispatches/{payload.kind}_{uuid.uuid4().hex[:10]}.{ext}"
    upload_url = storage.generate_upload_url(object_key, content_type=payload.content_type)
    return {
        "object_key": object_key,
        "upload_url": upload_url,
        "preview_url": storage.generate_preview_url(object_key),
    }


@router.post("/reverse-prompt")
async def reverse_engineer_viral_clip_prompt(
    payload: ReversePromptRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Operator NovaTV-replacement workflow:
    Trim viral video [start_sec, end_sec] (default 0-15s) -> extract keyframes -> reverse engineer
    0-0S storyboard prompt with dialogue/action/scene/before-after details, normalized packaging/unit nouns,
    leading '全程不要字幕', and strict anti-distortion/anti-clipping lock.
    """
    if payload.end_sec <= payload.start_sec:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="结束秒必须大于起始秒")

    res = await db.execute(
        select(Asset).where(Asset.id == payload.source_asset_id, Asset.team_id == current_user.team_id)
    )
    asset = res.scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="爆款源视频不存在")

    span = max(3, int(round(payload.end_sec - payload.start_sec)))
    trimmed_key: str | None = None
    keyframes_b64: list[str] = []

    work_root = Path(r"D:\AGY_Work\tmp_media")
    work_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aw_rev_", dir=str(work_root)) as tmp:
        tmp_dir = Path(tmp)
        src_mp4 = tmp_dir / "src.mp4"
        clip_mp4 = tmp_dir / "clip.mp4"
        try:
            storage.download_to_file(asset.object_key, str(src_mp4))
            await asyncio.to_thread(
                run_clip_segment_local,
                src_mp4,
                clip_mp4,
                payload.start_sec,
                payload.end_sec,
            )
            trimmed_key = f"team_{current_user.team_id}/reverse_clips/rev_{asset.id}_{uuid.uuid4().hex[:8]}.mp4"
            storage.upload_file(str(clip_mp4), trimmed_key, content_type="video/mp4")
            keyframes_b64 = await asyncio.to_thread(extract_video_keyframes_b64, clip_mp4.read_bytes(), 4)
        except Exception:
            # Allow graceful mock/text-only fallback if source object is non-video test stub
            keyframes_b64 = []

    pack_noun = payload.packaging_noun.strip() or "药盒"
    unit_noun = payload.unit_noun.strip() or "胶囊"
    provider = "mock:novatv-v2"
    prompt_text = ""

    if is_live_llm_enabled() and keyframes_b64:
        sys_prompt = (
            "你是资深短视频广告分镜反推专家（替代 NovaTV）。请严格输出 JSON 对象：{\"prompt\": \"...\"}。\n"
            "必须严格遵守以下硬规则：\n"
            "1. 开头第一句必须写明：全程不要字幕，不要配乐，视频比例9:16，口型同步、普通话自然表达，严禁人物手势变形、产品包装走形或画面穿帮。\n"
            "2. 必须明确写出【产品描述】【痛点】【环境设定】三大核心要素。\n"
            f"3. 按 0-5S / 5-10S / 10-{span}S 格式分段，每段把人物台词、表情动作、场景细节、机位视角合并为一段紧凑描述。\n"
            f"4. 视频中涉及的产品外包装统称为「{pack_noun}」，颗粒/贴剂统称为「{unit_noun}」。\n"
            "5. 若画面有颜色、形态或使用前后效果变化，必须重点描述变化前与变化后的具体视觉细节。\n"
            "6. 严禁输出任何屏幕字幕文字指令，禁止穿帮与手指畸形描述。"
        )
        user_prompt = (
            f"请分析这组来自《{asset.title}》（截取 {payload.start_sec:.0f}-{payload.end_sec:.0f}S）的关键帧，"
            f"输出可直接用于 9:16 15s AI 视频生成的反推分镜提示词。\n"
            f"产品描述：{payload.product_desc or '按画面实物包装与形态描述'}\n"
            f"核心痛点：{payload.pain_point or '按画面表现的困扰/痛点提炼'}\n"
            f"环境设定：{payload.environment_setting or '按原片实景光线与环境描述'}\n"
            f"补充要求：{payload.extra_instruction or '无'}"
        )
        parsed, meta = await chat_vision_json(sys_prompt, user_prompt, keyframes_b64)
        if isinstance(parsed, dict) and parsed.get("prompt"):
            prompt_text = str(parsed["prompt"]).strip()
            provider = f"dashscope:{meta.get('model', 'qwen3-vl-plus')}"

    if not prompt_text:
        t1 = max(3, span // 3)
        t2 = max(t1 + 3, (span * 2) // 3)
        p_desc = payload.product_desc.strip() or f"外观清晰的「{pack_noun}」与「{unit_noun}」"
        p_pain = payload.pain_point.strip() or "日常久坐/换季反复不适的真实困扰痛点"
        p_env = payload.environment_setting.strip() or "明亮自然光线的写实居家客厅环境，背景整洁无杂物"
        prompt_text = (
            f"生成一段视频 9:16 {span}s {ANTI_DISTORTION_LOCK}\n"
            f"【产品描述】{p_desc}\n"
            f"【核心痛点】{p_pain}\n"
            f"【环境设定】{p_env}\n"
            f"0-{t1}S：固定中近景写实视角，在{p_env}中，一位神情困扰的中年主角围绕「{p_pain}」向镜头开口说出普通话引入台词（口型同步自然）。\n"
            f"{t1}-{t2}S：镜头平稳推近至手部特写，主角自然拿起外观清晰的「{pack_noun}」（严格保持参考图长方盒外观与配色不变形），平稳取出「{unit_noun}」并配合口播演示日常使用动作，手指自然不穿帮。\n"
            f"{t2}-{span}S：切回中景，主角展示使用后的轻松舒展对比状态（前后神态与动作变化明显自然），自然手持「{pack_noun}」正对镜头收尾。"
        )

    if "全程不要字幕" not in prompt_text:
        prompt_text = f"全程不要字幕。{prompt_text}"

    return {
        "source_asset_id": asset.id,
        "source_title": asset.title,
        "start_sec": payload.start_sec,
        "end_sec": payload.end_sec,
        "trimmed_object_key": trimmed_key,
        "trimmed_preview_url": storage.generate_preview_url(trimmed_key) if trimmed_key else None,
        "provider": provider,
        "prompt": prompt_text,
    }


@router.post("/adapt-prompts")
async def adapt_prompts_by_operator_product(
    payload: AdaptPromptsRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    One-click rewrite of reverse-engineered prompt using operator's PRIVATE product details
    (appearance, usage/frequency, efficacy, symptom) + generate N differentiated variants
    (varying action/background/environment) + check & sanitize against team SHARED deduplicated taboos.
    """
    p_res = await db.execute(
        select(OperatorProduct).where(
            OperatorProduct.id == payload.product_id,
            OperatorProduct.team_id == current_user.team_id,
        )
    )
    product = p_res.scalar_one_or_none()
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="产品档案不存在")
    if current_user.role != UserRole.ADMIN.value and product.owner_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权调用其他运营的私有产品档案")

    t_res = await db.execute(
        select(ComplianceTaboo).where(
            ComplianceTaboo.team_id == current_user.team_id,
            ComplianceTaboo.product_name.in_([product.name, "通用"]),
        )
    )
    taboos = list(t_res.scalars().all())

    def _sanitize_with_taboos(text: str) -> tuple[str, list[dict]]:
        cleaned = text
        hits: list[dict] = []
        for tb in taboos:
            if tb.taboo_phrase and tb.taboo_phrase in cleaned:
                rep = tb.safe_replacement or ""
                cleaned = cleaned.replace(tb.taboo_phrase, rep)
                hits.append({"phrase": tb.taboo_phrase, "replacement": rep or "(已删除)"})
        return cleaned, hits

    product_anchor = (
        f"主体与产品锁定：【{product.name}】（主打：{product.primary_symptom or product.category}；"
        f"外观：{product.appearance_desc or '严格以参考图1实物包装为准'}；"
        f"用法用量：{product.usage_desc or '按说明书日常使用'}；"
        f"作用说明：{product.efficacy_desc or '日常舒适护理'}）。"
        "严禁产品包装盒变形、文字乱码、穿帮或人物手指走形，全程不要字幕。"
    )

    scene_pool = [
        ("客厅沙发自然日光", "起身舒展并自然展示产品盒", "38岁居家女性，穿浅米色针织衫"),
        ("阳光阳台窗边实景", "手持产品近景细节展示+演示日常用法", "45岁气质女士，穿浅蓝棉质衬衫"),
        ("现代写字楼茶水间", "久坐起身放松并向镜头递出产品盒", "40岁职场男士，穿深灰休闲POLO衫"),
        ("社区公园林荫步道", "散步停步正面口播+自然握持产品展示", "52岁精神阿姨，穿浅粉运动开衫"),
        ("温馨卧室梳妆台旁", "晚间睡前常规护理演示+轻松表情收尾", "35岁轻熟女性，穿素色家居服"),
        ("明亮厨房餐桌旁", "餐后自然拿出产品按说明使用", "48岁居家男士，穿浅色圆领卫衣"),
    ]

    variants: list[dict] = []
    provider = "mock:product-adapter"

    if is_live_llm_enabled():
        taboo_hint = "、".join(t.taboo_phrase for t in taboos[:30]) or "无"
        mode_rule = (
            "首次复刻模式：最大程度保留原片的镜头结构、动作与环境设定，仅精准替换为目标产品信息与合规文案。"
            if payload.mode == "faithful_first"
            else f"差异化裂变模式：围绕运营勾选的维度（{'、'.join(payload.vary_dimensions or ['文案表达'])}）生成明显区分的变体，其余保持稳定。"
        )
        sys_p = (
            "你是大健康广告提示词合规裂变专家。严格输出 JSON 数组，每项含 "
            "{\"title\": \"...\", \"diff_tag\": \"...\", \"prompt\": \"...\"}。\n"
            "硬要求：\n"
            "1. 必须把原提示词中的产品与用法替换为指定产品档案描述，首句保留「全程不要字幕」。\n"
            "2. 必须严格锁定产品外观与人物动作自然不走形、不穿帮、无多余手指，口型同步、普通话。\n"
            f"3. {mode_rule}\n"
            f"4. 严禁出现以下公用违规禁忌词：{taboo_hint}。"
        )
        user_p = (
            f"原反推提示词：\n{payload.base_prompt}\n\n"
            f"目标产品档案：\n{product_anchor}\n\n"
            f"请生成 {payload.count} 条提示词，模式：{payload.mode}，改动维度：{'、'.join(payload.vary_dimensions or ['文案表达'])}。"
        )
        parsed, meta = await chat_json(sys_p, user_p, temperature=0.45)
        if isinstance(parsed, list) and parsed:
            provider = f"dashscope:{meta.get('model', 'qwen-plus')}"
            for idx, item in enumerate(parsed[: payload.count], start=1):
                raw_p = str(item.get("prompt") or "").strip()
                if not raw_p:
                    continue
                if "全程不要字幕" not in raw_p:
                    raw_p = f"全程不要字幕。{raw_p}"
                clean_p, hits = _sanitize_with_taboos(raw_p)
                variants.append(
                    {
                        "index": idx,
                        "title": str(item.get("title") or f"{product.name}-裂变方案#{idx}"),
                        "diff_tag": str(item.get("diff_tag") or "动作+背景+环境差异"),
                        "prompt": clean_p,
                        "taboo_hits": hits,
                    }
                )

    if not variants:
        base_clean = payload.base_prompt.replace("药盒", f"{product.name}{product.packaging_noun}").replace(
            "胶囊", product.unit_noun
        )
        dims_label = "、".join(payload.vary_dimensions or ["文案表达"])
        for idx in range(1, payload.count + 1):
            bg, act, role = scene_pool[(idx - 1) % len(scene_pool)]
            if payload.mode == "faithful_first":
                composed = (
                    f"全程不要字幕。{product_anchor}\n"
                    f"【首次复刻 #{idx}】保留原片结构与景别，替换目标产品与合规文案。\n"
                    f"{base_clean}"
                )
                dtag = "首次复刻（原片结构为主）"
            else:
                composed = (
                    f"全程不要字幕。{product_anchor}\n"
                    f"【差异化设定 #{idx}（{dims_label}）】人物：{role}；环境背景：{bg}；核心动作：{act}。\n"
                    f"{base_clean}"
                )
                dtag = f"{dims_label} · {bg}"
            clean_p, hits = _sanitize_with_taboos(composed)
            variants.append(
                {
                    "index": idx,
                    "title": f"{product.name}-{'复刻' if payload.mode == 'faithful_first' else '裂变'}提示词#{idx}",
                    "diff_tag": dtag,
                    "prompt": clean_p,
                    "taboo_hits": hits,
                }
            )

    return {
        "product_id": product.id,
        "product_name": product.name,
        "primary_symptom": product.primary_symptom,
        "provider": provider,
        "taboo_rules_applied": len(taboos),
        "variants": variants,
    }


@router.get("")
async def list_dispatch_orders(
    scope: str = Query(default="mine", pattern="^(mine|all)$"),
    group_name: str | None = Query(default=None),
    operator_id: int | None = Query(default=None),
    project_name: str | None = Query(default=None),
    demand_type: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """
    1:1 Feishu Operator Dispatch Table listing (strict group isolation):
    - Admin: sees all team orders (optionally filtered by group_name / operator_id).
    - Operator: strictly isolated to own group_name (cannot view other groups!).
    - Editor: sees ONLY orders explicitly assigned to them.
    """
    stmt = select(DispatchOrder).where(DispatchOrder.team_id == current_user.team_id)

    if current_user.role == UserRole.EDITOR.value:
        my_a = await db.execute(
            select(DispatchAssignment.order_id).where(
                DispatchAssignment.team_id == current_user.team_id,
                DispatchAssignment.editor_id == current_user.id,
            )
        )
        my_order_ids = [r[0] for r in my_a.all()]
        if not my_order_ids:
            return []
        stmt = stmt.where(DispatchOrder.id.in_(my_order_ids))
    elif current_user.role == UserRole.OPERATOR.value:
        # Strict group isolation: operators NEVER view other groups' dispatch orders
        stmt = stmt.where(DispatchOrder.group_name == current_user.group_name)
        if scope == "mine":
            stmt = stmt.where(DispatchOrder.operator_id == current_user.id)
    else:
        if group_name and group_name.strip():
            stmt = stmt.where(DispatchOrder.group_name == group_name.strip())
        if operator_id is not None:
            stmt = stmt.where(DispatchOrder.operator_id == operator_id)

    if project_name and project_name.strip():
        stmt = stmt.where(DispatchOrder.project_name.ilike(f"%{project_name.strip()}%"))
    if demand_type and demand_type.strip():
        stmt = stmt.where(DispatchOrder.demand_type == demand_type.strip())

    res = await db.execute(
        stmt.order_by(
            DispatchOrder.priority_stars.desc(),
            DispatchOrder.demand_date.desc(),
            DispatchOrder.id.desc(),
        ).limit(200)
    )
    orders = list(res.scalars().all())
    if not orders:
        return []

    order_ids = [o.id for o in orders]
    a_res = await db.execute(
        select(DispatchAssignment)
        .where(DispatchAssignment.order_id.in_(order_ids))
        .order_by(DispatchAssignment.id.asc())
    )
    all_assigns = list(a_res.scalars().all())
    assign_by_order: dict[int, list[DispatchAssignment]] = {oid: [] for oid in order_ids}
    out_asset_ids: set[int] = set()
    for a in all_assigns:
        assign_by_order.setdefault(a.order_id, []).append(a)
        if a.output_asset_id:
            out_asset_ids.add(a.output_asset_id)

    assets_map: dict[int, Asset] = {}
    if out_asset_ids:
        as_res = await db.execute(select(Asset).where(Asset.id.in_(out_asset_ids)))
        assets_map = {x.id: x for x in as_res.scalars().all()}

    return [_serialize_order(o, assign_by_order.get(o.id, []), assets_map) for o in orders]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_dispatch_order(
    payload: DispatchCreateRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Create a 1:1 Feishu DispatchOrder with strict same-group dispatch guard & urgent notifications."""
    demand_type = payload.demand_type.strip()
    video_link = (payload.video_link or "").strip()
    if not video_link and demand_type not in OPTIONAL_LINK_DEMAND_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="非 AI待爆开头/纯文案开头 类型必须填写视频链接或编号",
        )

    unique_editor_ids = list(dict.fromkeys(payload.editor_ids))
    u_res = await db.execute(
        select(User).where(
            User.id.in_(unique_editor_ids),
            User.team_id == current_user.team_id,
            User.is_active.is_(True),
        )
    )
    editors_map = {u.id: u for u in u_res.scalars().all()}
    missing = [eid for eid in unique_editor_ids if eid not in editors_map]
    if missing:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"指派剪辑不存在：{missing}")

    # Strict no cross-group dispatch for operators
    if current_user.role == UserRole.OPERATOR.value:
        cross_group = [
            f"{editors_map[eid].display_name}({editors_map[eid].group_name})"
            for eid in unique_editor_ids
            if editors_map[eid].group_name != current_user.group_name
        ]
        if cross_group:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"严禁跨组派单！当前为「{current_user.group_name}」，不能派给：{', '.join(cross_group)}",
            )

    order = DispatchOrder(
        team_id=current_user.team_id,
        group_name=current_user.group_name,
        demand_date=payload.demand_date or date.today(),
        operator_id=current_user.id,
        operator_name=current_user.display_name or current_user.username,
        product_id=payload.product_id,
        project_name=payload.project_name.strip(),
        material_keyword=(payload.material_keyword or "").strip() or None,
        video_link=video_link,
        video_attachment_key=payload.video_attachment_key,
        image_keys=payload.image_keys,
        demand_type=demand_type,
        primary_symptom=(payload.primary_symptom or "").strip() or None,
        script_text=payload.script_text,
        remark=(payload.remark or "").strip() or None,
        priority_stars=payload.priority_stars,
        source_asset_id=payload.source_asset_id,
    )
    db.add(order)
    await db.flush()

    assigns: list[DispatchAssignment] = []
    for eid in unique_editor_ids:
        ed = editors_map[eid]
        a = DispatchAssignment(
            order_id=order.id,
            team_id=current_user.team_id,
            editor_id=ed.id,
            editor_name=ed.display_name or ed.username,
            progress_status="",
        )
        db.add(a)
        assigns.append(a)

    if payload.priority_stars >= 5:
        await create_and_push_notification(
            db=db,
            team_id=current_user.team_id,
            recipient_ids=unique_editor_ids,
            event_type="urgent_order",
            title=f"★★★★★ 5星特急分单 #{order.id}：{order.project_name}",
            content=f"{order.operator_name}（{order.group_name}）派发了特急单「{order.demand_type}」，请优先处理。",
            related_type="dispatch_order",
            related_id=order.id,
        )

    await db.commit()
    await db.refresh(order)
    for a in assigns:
        await db.refresh(a)
    return _serialize_order(order, assigns, {})


@router.patch("/{order_id}")
async def update_dispatch_order(
    order_id: int,
    payload: DispatchUpdateRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(DispatchOrder).where(
            DispatchOrder.id == order_id,
            DispatchOrder.team_id == current_user.team_id,
        )
    )
    order = res.scalar_one_or_none()
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分单记录不存在")
    if current_user.role != UserRole.ADMIN.value and order.operator_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅运营主管或派单运营本人可修改此分单")

    data = payload.model_dump(exclude_unset=True)
    new_editor_ids = data.pop("editor_ids", None)
    for k, v in data.items():
        setattr(order, k, v)

    if new_editor_ids is not None:
        unique_eids = list(dict.fromkeys(new_editor_ids))
        u_res = await db.execute(
            select(User).where(User.id.in_(unique_eids), User.team_id == current_user.team_id)
        )
        editors_map = {u.id: u for u in u_res.scalars().all()}
        cur_res = await db.execute(
            select(DispatchAssignment).where(DispatchAssignment.order_id == order.id)
        )
        cur_map = {a.editor_id: a for a in cur_res.scalars().all()}
        for eid, a in list(cur_map.items()):
            if eid not in unique_eids and a.progress_status != "completed":
                await db.delete(a)
        for eid in unique_eids:
            if eid not in cur_map and eid in editors_map:
                ed = editors_map[eid]
                db.add(
                    DispatchAssignment(
                        order_id=order.id,
                        team_id=current_user.team_id,
                        editor_id=ed.id,
                        editor_name=ed.display_name or ed.username,
                        progress_status="",
                    )
                )

    await db.commit()
    await db.refresh(order)
    a_res = await db.execute(
        select(DispatchAssignment)
        .where(DispatchAssignment.order_id == order.id)
        .order_by(DispatchAssignment.id.asc())
    )
    assigns = list(a_res.scalars().all())
    return _serialize_order(order, assigns, {})


@router.delete("/{order_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_dispatch_order(
    order_id: int,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> None:
    res = await db.execute(
        select(DispatchOrder).where(
            DispatchOrder.id == order_id,
            DispatchOrder.team_id == current_user.team_id,
        )
    )
    order = res.scalar_one_or_none()
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分单记录不存在")
    if current_user.role != UserRole.ADMIN.value and order.operator_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅运营主管或派单运营本人可删除此分单")
    await db.delete(order)
    await db.commit()


@router.post("/{order_id}/assignments/{assignment_id}/submit")
async def editor_submit_dispatch_output(
    order_id: int,
    assignment_id: int,
    payload: AssignmentSubmitRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Editor submits finished output for their assigned row -> automatically flips
    progress_status to 'completed' and applies standardized naming:
    YYYYMMDD-{project}-{operator}-{editor}-{order_id}.mp4
    """
    o_res = await db.execute(
        select(DispatchOrder).where(
            DispatchOrder.id == order_id,
            DispatchOrder.team_id == current_user.team_id,
        )
    )
    order = o_res.scalar_one_or_none()
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分单记录不存在")

    a_res = await db.execute(
        select(DispatchAssignment).where(
            DispatchAssignment.id == assignment_id,
            DispatchAssignment.order_id == order.id,
        )
    )
    assign = a_res.scalar_one_or_none()
    if assign is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="指派进度记录不存在")
    if current_user.role == UserRole.EDITOR.value and assign.editor_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="只能提交指派给自己的工单")

    assets_map: dict[int, Asset] = {}
    if payload.output_asset_id is not None:
        as_res = await db.execute(
            select(Asset).where(Asset.id == payload.output_asset_id, Asset.team_id == current_user.team_id)
        )
        out_asset = as_res.scalar_one_or_none()
        if out_asset is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="提交的成片素材不存在")
        assign.output_asset_id = out_asset.id
        assets_map[out_asset.id] = out_asset

    today_str = date.today().strftime("%Y%m%d")
    safe_kw = re.sub(r"[\\/:*?\"<>|\s]+", "", (order.material_keyword or order.demand_type or "素材"))[:18]
    safe_proj = re.sub(r"[\\/:*?\"<>|\s]+", "", order.project_name)[:24]
    safe_ed = re.sub(r"[\\/:*?\"<>|\s]+", "", assign.editor_name)[:16]
    # Final frozen naming standard: 分单号-素材关键字-产品名-日期-剪辑名.mp4
    assign.output_filename = f"{order.id}-{safe_kw}-{safe_proj}-{today_str}-{safe_ed}.mp4"
    assign.progress_status = "completed"
    assign.review_status = "pending"
    assign.submitted_at = datetime.now(timezone.utc)
    assign.downloaded_at = None

    await create_and_push_notification(
        db=db,
        team_id=current_user.team_id,
        recipient_ids=[order.operator_id],
        event_type="output_submitted",
        title=f"剪辑已交片待审片：#{order.id} {order.project_name}",
        content=f"{assign.editor_name} 已提交成片 {assign.output_filename}，请前往分单表审片验收。",
        related_type="dispatch_order",
        related_id=order.id,
    )

    await db.commit()
    await db.refresh(assign)
    return _serialize_assignment(assign, assets_map)


@router.post("/{order_id}/assignments/{assignment_id}/mark-downloaded")
async def mark_assignment_downloaded(
    order_id: int,
    assignment_id: int,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Record operator download timestamp (clears 48h idle warning)."""
    a_res = await db.execute(
        select(DispatchAssignment).where(
            DispatchAssignment.id == assignment_id,
            DispatchAssignment.order_id == order_id,
            DispatchAssignment.team_id == current_user.team_id,
        )
    )
    assign = a_res.scalar_one_or_none()
    if assign is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="指派进度记录不存在")
    assign.downloaded_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(assign)
    assets_map: dict[int, Asset] = {}
    if assign.output_asset_id:
        as_res = await db.execute(select(Asset).where(Asset.id == assign.output_asset_id))
        oa = as_res.scalar_one_or_none()
        if oa:
            assets_map[oa.id] = oa
    return _serialize_assignment(assign, assets_map)


@router.post("/{order_id}/assignments/{assignment_id}/ai-review")
async def run_ai_review_placeholder(
    order_id: int,
    assignment_id: int,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Phase-2 AI auto-review hook (currently records structured pre-check placeholder alongside manual review)."""
    o_res = await db.execute(
        select(DispatchOrder).where(
            DispatchOrder.id == order_id,
            DispatchOrder.team_id == current_user.team_id,
        )
    )
    order = o_res.scalar_one_or_none()
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分单记录不存在")
    a_res = await db.execute(
        select(DispatchAssignment).where(
            DispatchAssignment.id == assignment_id,
            DispatchAssignment.order_id == order.id,
        )
    )
    assign = a_res.scalar_one_or_none()
    if assign is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="指派进度记录不存在")

    t_res = await db.execute(
        select(ComplianceTaboo).where(
            ComplianceTaboo.team_id == current_user.team_id,
            ComplianceTaboo.product_name.in_([order.project_name, "通用"]),
        )
    )
    taboo_hits = [
        t.taboo_phrase for t in t_res.scalars().all() if t.taboo_phrase and t.taboo_phrase in (order.script_text or "")
    ]
    assign.ai_review_result = {
        "mode": "phase2_placeholder",
        "status": "warning" if taboo_hits else "manual_review_ready",
        "script_taboo_hits": taboo_hits,
        "checks": [
            {"item": "脚本文案公用禁忌词预检", "passed": len(taboo_hits) == 0, "detail": taboo_hits or "未命中"},
            {"item": "画面/口型/广审图 AI 模型自动审片", "passed": None, "detail": "已预留二期自动模型审片接口，一期以人工在线审片为主"},
        ],
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.commit()
    await db.refresh(assign)
    return {"assignment_id": assign.id, "ai_review_result": assign.ai_review_result}


@router.post("/{order_id}/assignments/{assignment_id}/review")
async def operator_review_and_audit_assignment(
    order_id: int,
    assignment_id: int,
    payload: AssignmentReviewRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Operator online review (accept / rework with mandatory reason + frame screenshots) &
    simplified ad audit backfill (passed / rejected).
    """
    o_res = await db.execute(
        select(DispatchOrder).where(
            DispatchOrder.id == order_id,
            DispatchOrder.team_id == current_user.team_id,
        )
    )
    order = o_res.scalar_one_or_none()
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分单记录不存在")
    if current_user.role != UserRole.ADMIN.value and order.operator_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅派单运营本人或主管可验收/回填过审")

    a_res = await db.execute(
        select(DispatchAssignment).where(
            DispatchAssignment.id == assignment_id,
            DispatchAssignment.order_id == order.id,
        )
    )
    assign = a_res.scalar_one_or_none()
    if assign is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="指派进度记录不存在")

    if payload.review_status == "rework":
        if not (payload.review_note and payload.review_note.strip()):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="打回返工时必须填写具体问题描述（可附问题截图）",
            )

    if payload.review_status is not None:
        assign.review_status = payload.review_status
        if payload.review_status == "rework":
            assign.progress_status = "in_progress"
    if payload.review_note is not None:
        assign.review_note = payload.review_note.strip() or None
    if payload.review_screenshot_keys is not None:
        assign.review_screenshot_keys = payload.review_screenshot_keys
    if payload.audit_status is not None:
        assign.audit_status = payload.audit_status
    if payload.audit_reject_reason is not None:
        assign.audit_reject_reason = payload.audit_reject_reason.strip() or None

    if payload.review_status == "rework":
        await create_and_push_notification(
            db=db,
            team_id=current_user.team_id,
            recipient_ids=[assign.editor_id],
            event_type="rework_requested",
            title=f"成片被打回返工：#{order.id} {order.project_name}",
            content=f"{order.operator_name} 审片打回：{assign.review_note}（附图 {len(assign.review_screenshot_keys or [])} 张）",
            related_type="dispatch_order",
            related_id=order.id,
        )

    harvested_taboos: list[str] = []
    if payload.audit_reject_reason and payload.audit_reject_reason.strip():
        parts = [p.strip() for p in re.split(r"[;；,，\n]+", payload.audit_reject_reason.strip()) if p.strip()]
        for phrase in parts[:10]:
            await upsert_dedup_taboo(
                db=db,
                team_id=current_user.team_id,
                product_name=order.project_name,
                taboo_phrase=phrase[:250],
                source_type="audit_feedback",
                created_by=current_user.id,
            )
            harvested_taboos.append(phrase[:250])

    await db.commit()
    await db.refresh(assign)
    assets_map: dict[int, Asset] = {}
    if assign.output_asset_id:
        as_res = await db.execute(select(Asset).where(Asset.id == assign.output_asset_id))
        oa = as_res.scalar_one_or_none()
        if oa:
            assets_map[oa.id] = oa

    data = _serialize_assignment(assign, assets_map)
    data["harvested_taboos"] = harvested_taboos
    return data
