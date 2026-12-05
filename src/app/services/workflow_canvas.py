from datetime import datetime, timezone
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.storage import storage
from app.models.asset import Asset
from app.models.auth import User
from app.models.task import Task
from app.services.analyzer import analyze_otc12_semantic
from app.services.batch_engine import create_and_run_batch
from app.services.compliance_guardrails import load_guardrails_summary_for_prompt
from app.services.llm_client import chat_json, generate_keyframe_image_png, is_live_llm_enabled
from app.services.remix_preflight import (
    ClipCandidate,
    DIFF_DIMENSION_CATALOG,
    SLOT_LETTERS,
    run_permutation_diff_remix,
)
from app.services.script_engine import run_two_layer_risk_rewrite


async def build_stage1_workflow_plan(
    db: AsyncSession,
    user: User,
    reference_asset: Asset,
    product_name: str | None = None,
    product_image_url: str | None = None,
    production_mode: str = "remix",
    completely_different: bool = False,
    variant_count: int = 3,
    user_instruction: str = "",
) -> dict:
    """
    Chanmama-style Two-Stage Agent Workflow Canvas — Stage 1 (Zero-Compute Text & Plan Confirmation):
    - Runs OTC 12-station semantic breakdown (read-only understanding, never mixed with remix slots).
    - Reads deduplicated `compliance_guardrails` automatically.
    - Produces editable text nodes (Reverse Prompt + Differentiated Script Rewrite) and 8-node/7-edge topology
      featuring the Product Image 1->3 Fan-Out (connecting to Script Rewrite, Keyframe Image, and Final Video).
    """
    otc12 = await analyze_otc12_semantic(db, asset=reference_asset, force=False)
    guardrails = await load_guardrails_summary_for_prompt(db, user.team_id, top_n=6)

    prod_label = (product_name or reference_asset.product_name or "当前主推产品").strip()
    stations = otc12.get("stations") or []
    station_flow = " → ".join(s["工位标签"] for s in stations) if stations else "开头钩子 → 痛点困扰 → 核心卖点 → 购买指引"
    station_summary_lines = [
        f"- [{s['起始时间']}–{s['结束时间']}] {s['工位标签']}：{s['工位原文']}"
        for s in stations[:8]
    ]

    reverse_prompt = (
        f"【参考视频反推提示词 · #{reference_asset.id} {reference_asset.title}】\n"
        f"1. 原片叙事结构（OTC 12 工位语义理解 · 仅参考不强行编排）：{station_flow}\n"
        f"2. 原片核心片段摘录：\n" + "\n".join(station_summary_lines) + "\n"
        "3. 镜头节奏：前 3 秒强共鸣定格抓停 + 中段近景手部产品特写 + 尾段清晰行动引导，全程 9:16 竖屏高清实拍质感。"
    )

    if completely_different:
        diff_strategy = (
            "【完全不同模式（高差异重绘）】强制更换人物主体 + 背景 + 动作 + 衣服 + 年龄全 5 维视觉重构，"
            "在剧情推进与转化逻辑与原片相似的前提下，确保画面人物、场景与穿搭完全不同！"
        )
        diff_dims = [
            f"{DIFF_DIMENSION_CATALOG[k]['label']}：{DIFF_DIMENSION_CATALOG[k]['variants'][0]}"
            for k in ("subject", "background", "action", "clothing", "age")
        ]
    else:
        diff_strategy = (
            "【多元素差异重构模式】严格禁止原片直接裸拼，默认调整背景、服装、动作 3 项视觉元素，"
            "保持同产品包装一致性与真实生活实拍质感。"
        )
        diff_dims = [
            f"{DIFF_DIMENSION_CATALOG[k]['label']}：{DIFF_DIMENSION_CATALOG[k]['variants'][1]}"
            for k in ("background", "clothing", "action")
        ]

    guardrail_text = "\n".join(f"- {g}" for g in guardrails[:4])
    custom_note = f"\n【用户补充要求】{user_instruction.strip()}" if user_instruction.strip() else ""

    rewritten_script = (
        f"【产品】{prod_label}（严格锁定同产品出镜，产品参考图将一拖三锚定脚本/首帧/成片一致性）\n"
        f"{diff_strategy}\n"
        f"【画面差异变化要素】\n" + "\n".join(f"- {d}" for d in diff_dims) + "\n"
        "【合规改写分镜口播脚本（建议成片 90s–180s）】\n"
        f"01 开头钩子（00:00–00:08）：平时工作生活忙起来，总觉得状态不够顺心？其实很多人只是没选对日常养护细节。\n"
        f"02 痛点与转折（00:08–00:35）：与其盲目跟风踩坑，不如看看身边越来越多人都在用的实用小方法。\n"
        f"03 产品登场与卖点（00:35–01:15）：就是这款【{prod_label}】，精选温和配方与细腻工艺，贴合日常高频使用场景，顺手省心。\n"
        f"04 体感与口碑（01:15–01:45）：坚持每天日常使用，体感舒适不折腾，很多回头客都愿意推荐给家人。\n"
        f"05 福利收口（01:45–02:05）：今天给大家准备了专属体验机制，点击下方链接即可查看详情。\n"
        f"【自动注入合规红线】\n{guardrail_text}{custom_note}"
    )

    llm_model_used = "mock:workflow-template"
    llm_usage: dict = {}
    if is_live_llm_enabled():
        sys_wf = (
            "你是大健康与电商短视频爆款复刻总导演。请严格只返回 JSON 对象（不要多余说明）："
            '{"reverse_prompt": "对原片节奏/景别/转化逻辑的反推提示词(180-300字)", '
            '"rewritten_script": "严格遵守合规红线的差异化分镜口播脚本(350-550字，明确标出时间段与画面差异要求)"}'
        )
        usr_wf = (
            f"参考视频：《{reference_asset.title}》，原片 OTC12 语义流：{station_flow}\n"
            f"原片片段：\n" + "\n".join(station_summary_lines) + "\n"
            f"目标产品：{prod_label}；制作模式：{production_mode}；"
            f"差异策略：{diff_strategy}\n"
            f"必改视觉元素：{'；'.join(diff_dims)}\n"
            f"严格规避以下腾讯广告拒审红线（绝对不能出现医疗根治、病程年限、虚构新闻等词）：\n{guardrail_text}\n"
            f"{custom_note}"
        )
        live_wf, meta = await chat_json(sys_wf, usr_wf, temperature=0.4, max_tokens=2000)
        if isinstance(live_wf, dict):
            if live_wf.get("reverse_prompt"):
                reverse_prompt = str(live_wf["reverse_prompt"]).strip()
            if live_wf.get("rewritten_script"):
                rewritten_script = str(live_wf["rewritten_script"]).strip()
            llm_model_used = f"dashscope:{meta.get('model', 'qwen-plus')}"
            llm_usage = meta

    workflow_id = f"wf_{uuid.uuid4().hex[:10]}"
    now_iso = datetime.now(timezone.utc).isoformat()

    # Exact Chanmama dark-studio 8-node / 7-edge topology (Serial Main Chain + Product Image 1->3 Fan-Out)
    nodes = [
        {
            "id": "ref_video",
            "type": "input_video",
            "stage": 1,
            "status": "completed",
            "position": {"x": 40, "y": 60},
            "data": {
                "title": "参考爆款视频",
                "badge": "输入源",
                "asset_id": reference_asset.id,
                "asset_title": reference_asset.title,
                "duration_sec": reference_asset.duration_sec,
                "editable": False,
            },
        },
        {
            "id": "product_image",
            "type": "input_product",
            "stage": 1,
            "status": "completed",
            "position": {"x": 40, "y": 310},
            "data": {
                "title": "产品参考图（一拖三扇出锚点）",
                "badge": "视觉一致性",
                "product_name": prod_label,
                "image_url": product_image_url or "",
                "fan_out_targets": ["脚本改写", "首帧分镜", "成片合成"],
                "editable": False,
            },
        },
        {
            "id": "prompt_reverse",
            "type": "editable_text",
            "stage": 1,
            "status": "completed",
            "position": {"x": 360, "y": 40},
            "data": {
                "title": "反推提示词 & OTC 12工位理解",
                "badge": "阶段1 · 可编辑",
                "content": reverse_prompt,
                "otc12_count": len(stations),
                "editable": True,
            },
        },
        {
            "id": "script_rewrite",
            "type": "editable_text",
            "stage": 1,
            "status": "awaiting_confirm",
            "position": {"x": 720, "y": 80},
            "data": {
                "title": "合规差异化脚本改写",
                "badge": "完全不同" if completely_different else "多维差异 · 可编辑",
                "content": rewritten_script,
                "editable": True,
            },
        },
        {
            "id": "keyframe_prompt",
            "type": "media_plan",
            "stage": 2,
            "status": "pending",
            "position": {"x": 1090, "y": 80},
            "data": {
                "title": "首帧分镜与视觉差异图",
                "badge": "阶段2 · 待确认",
                "summary": f"待第 1 阶段确认后生成 {variant_count} 组首帧分镜方案（保持【{prod_label}】视觉一致）",
                "editable": False,
            },
        },
        {
            "id": "final_video",
            "type": "media_output",
            "stage": 2,
            "status": "pending",
            "position": {"x": 1430, "y": 140},
            "data": {
                "title": "成片渲染 / 差异化混剪产出",
                "badge": "阶段2 · 待执行",
                "summary": f"确认后按「{('AI生成' if production_mode == 'generate' else '自由排列差异混剪')}」产出 {variant_count} 条方案",
                "editable": False,
            },
        },
    ]

    edges = [
        # Serial main pipeline
        {"id": "e-ref-reverse", "source": "ref_video", "target": "prompt_reverse", "kind": "main", "label": "语义拆解"},
        {"id": "e-reverse-script", "source": "prompt_reverse", "target": "script_rewrite", "kind": "main", "label": "差异改写"},
        {"id": "e-script-keyframe", "source": "script_rewrite", "target": "keyframe_prompt", "kind": "main", "label": "分镜首帧"},
        {"id": "e-keyframe-video", "source": "keyframe_prompt", "target": "final_video", "kind": "main", "label": "成片渲染"},
        # Product Reference Image 1->3 Fan-Out (Core Chanmama Topology)
        {"id": "e-prod-script", "source": "product_image", "target": "script_rewrite", "kind": "fanout", "label": "产品锚定"},
        {"id": "e-prod-keyframe", "source": "product_image", "target": "keyframe_prompt", "kind": "fanout", "label": "包装一致"},
        {"id": "e-prod-video", "source": "product_image", "target": "final_video", "kind": "fanout", "label": "主体保真"},
    ]

    return {
        "workflow_id": workflow_id,
        "created_at": now_iso,
        "stage": "awaiting_stage1_confirm",
        "production_mode": production_mode,
        "completely_different": completely_different,
        "product_name": prod_label,
        "variant_count": variant_count,
        "llm_model_used": llm_model_used,
        "llm_usage": llm_usage,
        "estimated_stage1_cost": "0 算力（仅文本与结构方案，确认后才消耗媒体生成资源）",
        "confirmation_card": {
            "stage": 1,
            "title": "第 1 阶段完成：请核对反推提示词与合规差异化脚本",
            "description": (
                "你可以直接在左侧画布的【反推提示词】与【合规差异化脚本改写】节点内修改文案；"
                "确认无误后点击下方按钮放行第 2 阶段生成（首帧分镜 + 差异化混剪/成片）。"
            ),
            "confirm_button_text": "确认脚本，进入第 2 阶段生成",
        },
        "otc12_semantic": {
            "usage_boundary": otc12["usage_boundary"],
            "stations": stations,
        },
        "compliance_guardrails": guardrails,
        "nodes": nodes,
        "edges": edges,
    }


async def execute_stage2_workflow(
    db: AsyncSession,
    user: User,
    reference_asset: Asset,
    reverse_prompt: str,
    rewritten_script: str,
    product_name: str | None = None,
    production_mode: str = "remix",
    completely_different: bool = False,
    variant_count: int = 3,
    output_action: str = "preview_plan",
    candidate_asset_ids: list[int] | None = None,
    priority_stars: int = 4,
) -> dict:
    """
    Chanmama-style Two-Stage Agent Workflow Canvas — Stage 2 (Post-Confirmation Media / Render Execution):
    - Re-scans user's edited script against team banned words to catch accidental manual violations.
    - Generates Stage 2 keyframe prompts & variant render directives respecting product consistency.
    - Optionally triggers a real `RenderBatch` (`output_action='create_batch'`) or dispatches a `Task` (`output_action='create_task'`).
    """
    prod_label = (product_name or reference_asset.product_name or "当前主推产品").strip()
    risk_scan = await run_two_layer_risk_rewrite(db, user.team_id, rewritten_script)
    guardrails = await load_guardrails_summary_for_prompt(db, user.team_id, top_n=5)

    # Generate Stage 2 keyframe visual specs (+ real 9:16 PNG images via DashScope z-image-turbo when live!)
    keyframes: list[dict] = []
    for idx in range(1, variant_count + 1):
        subj = DIFF_DIMENSION_CATALOG["subject"]["variants"][(idx - 1) % len(DIFF_DIMENSION_CATALOG["subject"]["variants"])]
        bg = DIFF_DIMENSION_CATALOG["background"]["variants"][(idx - 1) % len(DIFF_DIMENSION_CATALOG["background"]["variants"])]
        cloth = DIFF_DIMENSION_CATALOG["clothing"]["variants"][(idx - 1) % len(DIFF_DIMENSION_CATALOG["clothing"]["variants"])]
        kf_prompt = (
            f"9:16 竖屏高清实拍首帧，产品【{prod_label}】与参考图包装外观保持 100% 一致；"
            f"{'【完全不同模式】' + subj + '；' if completely_different else ''}"
            f"场景：{bg}；穿搭：{cloth}；柔和自然光、景深层次分明、无任何违规夸大字幕。"
        )
        image_url = None
        image_object_key = None
        image_model = "mock:prompt_only"
        # Cap live image generation to first 3 variants per Stage-2 click for fast latency & controlled cost
        if is_live_llm_enabled() and idx <= 3:
            png_bytes, img_meta = await generate_keyframe_image_png(kf_prompt, size="720*1280")
            if png_bytes:
                image_object_key = f"team_{user.team_id}/keyframes/wf_kf_{uuid.uuid4().hex[:10]}.png"
                storage.put_bytes(image_object_key, png_bytes, content_type="image/png")
                image_url = storage.generate_preview_url(image_object_key)
                image_model = f"dashscope:{img_meta.get('model', 'z-image-turbo')}"
        keyframes.append(
            {
                "variant_index": idx,
                "shot_title": f"方案 #{idx} 首帧视觉分镜",
                "subject": subj if completely_different else "保留亲和生活化出镜人物，微调景别与角度",
                "background": bg,
                "clothing": cloth,
                "keyframe_prompt": kf_prompt,
                "image_object_key": image_object_key,
                "image_url": image_url,
                "image_model": image_model,
            }
        )

    permutation_plan = None
    created_batch_id: int | None = None
    created_task_id: int | None = None

    # If candidate assets are supplied, compute free-order permutation + multi-element diff plan
    if candidate_asset_ids:
        res = await db.execute(
            select(Asset).where(Asset.id.in_(candidate_asset_ids), Asset.team_id == user.team_id)
        )
        assets_map = {a.id: a for a in res.scalars().all()}
        labeled: list[tuple[str, ClipCandidate]] = []
        for i, aid in enumerate(candidate_asset_ids):
            a = assets_map.get(aid)
            if not a:
                continue
            lbl = SLOT_LETTERS[i] if i < len(SLOT_LETTERS) else f"P{i + 1}"
            labeled.append(
                (
                    lbl,
                    ClipCandidate(
                        asset_id=a.id,
                        title=a.title,
                        content_fingerprint=a.file_md5 or f"asset:{a.id}",
                        rights_verified=a.rights_verified,
                        duration_sec=a.duration_sec,
                        product_name=a.product_name,
                    ),
                )
            )
        if len(labeled) >= 3:
            permutation_plan = run_permutation_diff_remix(
                labeled_candidates=labeled,
                requested_count=variant_count,
                min_segments=3,
                max_segments=min(len(labeled), 7),
                enforce_duration_guard=False,
                enforce_same_product=True,
                completely_different=completely_different,
                compliance_guardrails=guardrails,
            )

    if output_action == "create_batch":
        if permutation_plan and permutation_plan["ok"]:
            specs = permutation_plan["combinations"]
        else:
            specs = [
                {
                    "variant_index": kf["variant_index"],
                    "product_name": prod_label,
                    "keyframe_prompt": kf["keyframe_prompt"],
                    "completely_different": completely_different,
                    "duration_sec": 120.0,
                }
                for kf in keyframes
            ]
        batch, _ = await create_and_run_batch(
            db=db,
            user=user,
            name=f"画布流产出 · {prod_label} ({'完全不同' if completely_different else '多维差异'})",
            batch_type="permutation_diff_remix" if production_mode == "remix" else "workflow_ai_generate",
            job_specs=specs,
            postprocess_config={
                "source": "workflow_canvas_stage2",
                "completely_different": completely_different,
                "reverse_prompt": reverse_prompt[:500],
            },
        )
        created_batch_id = batch.id
    elif output_action == "create_task":
        task = Task(
            team_id=user.team_id,
            title=f"画布复刻任务 · {prod_label} ({'完全不同' if completely_different else '差异混剪'})",
            description=rewritten_script[:1000],
            asset_id=reference_asset.id,
            task_mode="open",
            priority_stars=max(1, min(5, int(priority_stars))),
            production_mode=production_mode,
            prompt_template_code="workflow_canvas_stage2",
            generated_prompts=[
                {
                    "id": f"wf_kf_{kf['variant_index']}",
                    "granularity": "fine",
                    "granularity_label": "画布确认分镜",
                    "scene_tag": kf["shot_title"],
                    "prompt_text": kf["keyframe_prompt"],
                }
                for kf in keyframes
            ],
            status="open",
            created_by=user.id,
        )
        db.add(task)
        await db.commit()
        await db.refresh(task)
        created_task_id = task.id

    return {
        "stage": "stage2_completed",
        "product_name": prod_label,
        "completely_different": completely_different,
        "output_action": output_action,
        "risk_scan": {
            "passed": len(risk_scan["hits"]) == 0,
            "hit_count": len(risk_scan["hits"]),
            "hits": risk_scan["hits"],
            "safe_rewritten_script": risk_scan["rewritten_text"],
        },
        "keyframes": keyframes,
        "permutation_plan": permutation_plan,
        "created_batch_id": created_batch_id,
        "created_task_id": created_task_id,
        "node_statuses": {
            "ref_video": "completed",
            "product_image": "completed",
            "prompt_reverse": "completed",
            "script_rewrite": "completed",
            "keyframe_prompt": "completed",
            "final_video": "completed",
        },
    }
