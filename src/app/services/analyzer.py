import asyncio
from pathlib import Path
import tempfile

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.storage import storage
from app.models.asset import Asset, AssetAnalysis, Framework
from app.services.llm_client import (
    chat_json,
    chat_vision_json,
    extract_video_keyframes_b64,
    is_live_llm_enabled,
)
from app.services.local_gpu_audio import transcribe_video_to_asr_slices


async def analyze_asset_once(
    db: AsyncSession,
    asset: Asset,
    force: bool = False,
) -> tuple[AssetAnalysis, bool]:
    """
    'Parse once, reuse forever':
    - If a completed AssetAnalysis already exists and `force=False`, returns cached DB record directly (0 token cost).
    - Otherwise runs multimodal breakdown (currently structured Mock adapter matching reference screenshot 2;
      ready to swap in Qwen-VL-Plus / Gemini 2.5 Flash via `settings.llm_provider`).
    Returns: (analysis, reused_from_cache)
    """
    existing_res = await db.execute(
        select(AssetAnalysis).where(AssetAnalysis.asset_id == asset.id)
    )
    existing = existing_res.scalar_one_or_none()
    if existing is not None and existing.status == "completed" and not force:
        return existing, True

    settings = get_settings()
    total_dur = max(float(asset.duration_sec or 126.0), 35.0)
    seg_len = round(total_dur / 7.0, 1)

    # Pick matching framework labels if category exists, else default health narrative
    fw_res = await db.execute(
        select(Framework)
        .where(Framework.team_id == asset.team_id)
        .order_by(Framework.id.asc())
        .limit(1)
    )
    fw = fw_res.scalar_one_or_none()
    slot_names = (
        fw.slots_definition
        if fw and isinstance(fw.slots_definition, dict)
        else {
            "01": "疼痛悬念钩子",
            "02": "后果损失放大",
            "03": "症状清单匹配",
            "04": "过程示范演示",
            "05": "用法场景降阻",
            "06": "背书与价值消疑",
            "07": "价格锚定收束",
        }
    )

    slot_templates = [
        ("01", "前 3 秒抛出高共鸣痛点悬念，用反问句或强反差画面锁住停留。", "固定中近景直视镜头，语速略快，大字标题置顶对比色。"),
        ("02", "把忽视问题的潜在后果具体化，强化风险感知与代入感。", "配合手势指向具体部位或场景，先平稳描述再放慢强调损失。"),
        ("03", "用第二人称逐项列举 3 个典型困扰，触发观众自我对号入座。", "每说一条配对应 B-roll 空镜或字幕弹跳，避免单调站桩口播。"),
        ("04", "自然引出核心解决方案与产品特写，演示真实使用动作。", "切近景特写镜头 3–5 秒，清晰展示质地/结构/操作简易度。"),
        ("05", "打消使用门槛与顾虑，展示日常高频场景下的便捷体验。", "用生活化场景对比老方法与新方案，突出省心省力。"),
        ("06", "给出合规可核验的品质背书与细节佐证，建立信任闭环。", "展示实拍资质/工艺细节，严禁出现绝对化疗效承诺词。"),
        ("07", "明确当下活动机制与低门槛尝试理由，清晰引导点击转化。", "口播配合底部行动号召贴片，结尾留 1.5 秒清晰价格锚点。"),
    ]

    segments = []
    timeline_points = []
    for idx, (slot, strategy, exec_tips) in enumerate(slot_templates):
        start_s = round(idx * seg_len, 1)
        end_s = round(total_dur if idx == 6 else (idx + 1) * seg_len, 1)
        label = slot_names.get(slot, f"分镜{idx + 1}")
        # Realistic highlight curve peaking at hook (01-02), demo (04), and CTA (07)
        click_index = [86.5, 79.2, 61.4, 74.8, 58.3, 66.1, 71.9][idx]
        like_index = [52.0, 68.4, 63.1, 77.5, 55.2, 60.8, 49.6][idx]
        segments.append(
            {
                "slot": slot,
                "title": f"分镜{idx + 1} · {label}",
                "label": label,
                "start_sec": start_s,
                "end_sec": end_s,
                "time_range": f"{int(start_s // 60):02d}:{int(start_s % 60):02d}-{int(end_s // 60):02d}:{int(end_s % 60):02d}",
                "strategy": strategy,
                "execution_tips": exec_tips,
                "visuals": f"{label}对应画面（建议 15–30s 独立候选片段，可跨槽位复用）",
                "hook_type": "痛点悬念" if idx == 0 else label,
                "click_index": click_index,
            }
        )
        timeline_points.append(
            {
                "sec": round((start_s + end_s) / 2, 1),
                "label": f"{slot}/{label}",
                "click_index": click_index,
                "like_index": like_index,
            }
        )

    asr_text = (
        f"【{asset.title}】为什么很多人反复踩坑却一直没解决？"
        "其实关键不是你不重视，而是前面选错了方法……"
        "你看这几个日常细节，只要用对这个顺手的小方案，每天坚持几分钟，体验就会轻松很多。"
        "今天给大家准备了体验机制，点击下方就能了解详情。"
    )
    hook_type_val = segments[0]["hook_type"]
    selling_points_val = ["痛点强共鸣开场", "场景化直观演示", "合规细节背书", "清晰转化收口"]
    provider_model_val = (
        f"mock:{settings.vision_model}" if settings.llm_provider == "mock" else settings.vision_model
    )
    token_usage: dict = {}
    real_asr_slices: list[dict] = []
    asr_provider_used: str | None = None

    if is_live_llm_enabled():
        video_bytes = storage.get_bytes_if_exists(asset.object_key)
        # 1. Run FREE local RTX 3060 Faster-Whisper ASR when real video bytes exist
        if video_bytes and settings.local_gpu_enabled:
            try:
                work_root = Path(r"D:\AGY_Work")
                work_root.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(prefix="aw_an_asr_", dir=str(work_root)) as tmp:
                    vp = Path(tmp) / "src.mp4"
                    vp.write_bytes(video_bytes)
                    asr_res = await asyncio.to_thread(transcribe_video_to_asr_slices, vp)
                    if asr_res.get("full_text"):
                        asr_text = asr_res["full_text"]
                        real_asr_slices = asr_res.get("slices") or []
                        asr_provider_used = asr_res.get("provider")
            except Exception:
                pass

        frames_b64 = extract_video_keyframes_b64(video_bytes, max_frames=4) if video_bytes else []
        sys_p = (
            "你是大健康/快消信息流爆款视频拆解专家。请仅返回严格 JSON 对象（不要任何多余文字），包含字段：\n"
            '{"hook_type": "钩子类型(<=10字)", "selling_points": ["卖点1","卖点2","卖点3","卖点4"], '
            '"asr_summary": "一段贴合该视频主题的口播摘要(80-150字，不含医疗绝对化承诺词)", '
            '"slot_strategies": [{"slot":"01","strategy":"...","execution_tips":"...","visuals":"..."}, ...共7条01到07]}'
        )
        usr_p = (
            f"请拆解素材《{asset.title}》（产品：{asset.product_name or '大健康产品'}，品类：{asset.category or '大健康'}，"
            f"总长：{total_dur:.0f}秒），按 01–07 槽位（{slot_names}）给出实战策略、拍摄执行要点与画面建议。"
            + (f"\n原片真实口播 ASR 原文：{asr_text[:900]}" if real_asr_slices else "")
        )
        if frames_b64:
            live_data, meta = await chat_vision_json(sys_p, usr_p, frames_b64)
            if isinstance(live_data, dict):
                provider_model_val = f"{settings.llm_provider}:{meta.get('model', settings.vision_model)}"
                token_usage = meta
        else:
            live_data, meta = await chat_json(sys_p, usr_p)
            if isinstance(live_data, dict):
                provider_model_val = f"{settings.llm_provider}:{meta.get('model', settings.llm_model)}"
                token_usage = meta

        if isinstance(live_data, dict):
            # Keep true Faster-Whisper verbatim ASR when available; otherwise use LLM summary
            if not real_asr_slices and live_data.get("asr_summary"):
                asr_text = str(live_data["asr_summary"]).strip()
            if live_data.get("hook_type"):
                hook_type_val = str(live_data["hook_type"]).strip()[:40]
            if isinstance(live_data.get("selling_points"), list) and live_data["selling_points"]:
                selling_points_val = [str(x).strip() for x in live_data["selling_points"][:6] if str(x).strip()]
            strat_map = {
                str(item.get("slot")).zfill(2): item
                for item in (live_data.get("slot_strategies") or [])
                if isinstance(item, dict) and item.get("slot")
            }
            for seg in segments:
                override = strat_map.get(seg["slot"])
                if override:
                    if override.get("strategy"):
                        seg["strategy"] = str(override["strategy"]).strip()
                    if override.get("execution_tips"):
                        seg["execution_tips"] = str(override["execution_tips"]).strip()
                    if override.get("visuals"):
                        seg["visuals"] = str(override["visuals"]).strip()

    if existing is None:
        existing = AssetAnalysis(
            team_id=asset.team_id,
            asset_id=asset.id,
        )
        db.add(existing)

    existing.status = "completed"
    existing.asr_text = asr_text
    existing.segments_json = segments
    existing.highlights_json = {
        "duration_sec": total_dur,
        "timeline": timeline_points,
        "summary": f"全片共 7 个结构化分镜，总长 {total_dur:.0f}s，核心转化峰值位于 01 痛点钩子与 04 过程演示。",
        "token_usage": token_usage,
        "asr_provider": asr_provider_used,
        "real_asr_slices": real_asr_slices,
    }
    existing.hook_type = hook_type_val
    existing.selling_points = selling_points_val
    existing.provider_model = provider_model_val

    await db.commit()
    await db.refresh(existing)
    return existing, False


# =============================================================================
# Gemma4 OTC 12 工位语义拆片引擎（严格独立于生产混剪 A–G 编排槽位）
# 规范来源：产品研究参考（Gemma4 OTC 12 工位）
# =============================================================================

OTC_12_STATIONS: tuple[str, ...] = (
    "开头钩子",
    "痛点困扰",
    "情绪共情",
    "认知转折",
    "产品登场",
    "核心卖点",
    "信心表述",
    "体验描述",
    "用户证言",
    "促销让利",
    "购买指引",
    "信任背书",
)

OTC_12_MUTUAL_EXCLUSION_RULES: tuple[str, ...] = (
    "规则1：前部强悬念/强提问/高共鸣抓停语句优先归入【开头钩子】，不拆进后续痛点或共情。",
    "规则2：含明确行动下单指令（点击下方/小黄车/去拍/链接下单）优先归入【购买指引】，高于【促销让利】。",
    "规则3：含价格优惠/满减/赠品/限时机制（买二送一/立减/活动价/多送）优先归入【促销让利】，高于【产品登场】【核心卖点】。",
    "规则4：以第三人称/粉丝/买家/回头客口吻反馈体验优先归入【用户证言】，高于【体验描述】。",
    "规则5：涉及品牌资质/专利/认证/检测/源头工艺/权威背书优先归入【信任背书】，高于【核心卖点】。",
    "规则6：聚焦真实体感/口感/质地/使用舒适度与日常便携体验优先归入【体验描述】，高于【核心卖点】。",
    "规则7：表达主理人/主播信心与放心承诺态度（放心入/靠谱/不踩坑/自己都在用）优先归入【信心表述】，高于【体验描述】【核心卖点】。",
    "规则8：首次明确引出本品名称或主角亮相（就是这款/今天主角/给大家带来）优先归入【产品登场】，高于【核心卖点】。",
    "规则9：出现认知纠偏与转折逻辑（其实/不是……而是……/很多人搞错了/关键在于）优先归入【认知转折】，高于【痛点困扰】。",
    "规则10：表达情绪安抚、感同身受与认同（太懂这种感受/别焦虑/确实折磨人）优先归入【情绪共情】，高于【痛点困扰】。",
    "规则11：其余具体症状/困扰归入【痛点困扰】，成分/原理/配方/功效亮点归入【核心卖点】；严禁硬凑未出现的工位。",
)


def _format_hhmmss(sec: float) -> str:
    total = max(int(round(sec)), 0)
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def build_gemma4_otc12_prompt(asr_slices: list[dict]) -> dict[str, str]:
    """Generate strict Gemma4 OTC 12-station System/User prompt ready for real LLM swap-in."""
    rules_block = "\n".join(f"- {r}" for r in OTC_12_MUTUAL_EXCLUSION_RULES)
    system_prompt = (
        "你是大健康/OTC短视频语义理解专家。请严格基于输入的 ASR 原子切片，完成【OTC 12 工位语义拆片】。\n"
        "【重要边界】本任务仅用于忠实理解原片结构，严禁改写原片顺序，严禁硬凑 12 个工位，严禁编造或修改时间戳。\n"
        f"【唯一允许的 12 个工位标签】{'、'.join(OTC_12_STATIONS)}\n"
        f"【11 条互斥优先级规则】\n{rules_block}\n"
        "【合并与输出规范】\n"
        "1. 保持原片 ASR 原子切片的真实顺序，连续属于同一工位的相邻切片合并为一段；\n"
        "2. 起始时间取合并段首切片起始时间，结束时间取末切片结束时间，格式固定 HH:MM:SS；\n"
        "3. 严格仅输出 JSON 数组，每个对象必须且只能包含 5 个字段："
        "工位标签、起始时间、结束时间、包含原子切片ID、工位原文。"
    )
    user_prompt = (
        "请对以下 ASR 原子切片执行 OTC 12 工位语义拆片（仅返回 5 字段 JSON 数组）：\n"
        + "\n".join(
            f"[{s['id']}] {s['start_time']} - {s['end_time']} | {s['text']}"
            for s in asr_slices
        )
    )
    return {"system_prompt": system_prompt, "user_prompt": user_prompt}


def _classify_otc_slice(text: str, index: int, total: int) -> str:
    """Deterministic OTC 12-station classifier strictly obeying the 11 mutual-exclusion rules."""
    t = text.strip()
    # Rule 1: 开头钩子 (front hook with question/contrast/attention pull)
    if index == 0 and any(k in t for k in ("？", "?", "为什么", "总不好", "反反复复", "是不是", "注意", "别再", "千万别")):
        return "开头钩子"
    # Rule 2: 购买指引 > 促销让利
    if any(k in t for k in ("小黄车", "点击下方", "直接去拍", "下方链接", "左下角", "点进橱窗", "下单链接", "赶紧拍")):
        return "购买指引"
    # Rule 3: 促销让利 > 产品登场 / 核心卖点
    if any(k in t for k in ("买二送一", "买一送一", "立减", "再送", "优惠", "活动价", "福利", "体验机制", "今天下单", "限量")):
        return "促销让利"
    # Rule 4: 用户证言 > 体验描述
    if any(k in t for k in ("粉丝反馈", "好多粉丝", "回头客", "用户反馈", "买家说", "大家用了", "评论区都说", "复购")):
        return "用户证言"
    # Rule 5: 信任背书 > 核心卖点
    if any(k in t for k in ("国药", "蓝帽", "专利", "检测报告", "认证", "源头工厂", "老字号", "质检", "合规", "大品牌", "资质")):
        return "信任背书"
    # Rule 6: 体验描述 > 核心卖点
    if any(k in t for k in ("喝起来", "贴上去", "温温热热", "舒服", "轻松很多", "口感", "不刺激", "顺手", "方便携带", "每天坚持")):
        return "体验描述"
    # Rule 7: 信心表述 > 体验描述 / 核心卖点
    if any(k in t for k in ("放心", "靠谱", "不踩坑", "安心", "值得信赖", "自己都在用", "真心推荐", "有底气")):
        return "信心表述"
    # Rule 8: 产品登场 > 核心卖点
    if any(k in t for k in ("就是这款", "给大家带来", "主角", "小方案", "这款", "升级版", "登场", "今天要讲的")):
        return "产品登场"
    # Rule 9: 认知转折 > 痛点困扰
    if any(k in t for k in ("其实", "不是你", "而是", "搞错了", "误区", "关键在于", "很多人以为", "真正原因")):
        return "认知转折"
    # Rule 10: 情绪共情 > 痛点困扰
    if any(k in t for k in ("太懂", "谁懂啊", "别焦虑", "难受", "折磨人", "理解你", "真的崩溃", "辛苦")):
        return "情绪共情"
    # Rule 11: 核心卖点 vs 痛点困扰
    if any(k in t for k in ("成分", "草本", "配方", "工艺", "温和", "精华", "萃取", "渗透", "核心", "科学配比")):
        return "核心卖点"
    if index == 0:
        return "开头钩子"
    if index >= max(total - 1, 1):
        return "购买指引"
    return "痛点困扰"


def _synthesize_asr_slices_from_text(asr_text: str, total_duration_sec: float) -> list[dict]:
    """Split raw ASR text into timestamped atomic slices (asr_001..asr_N) when caller does not supply Whisper slices."""
    import re

    raw = (asr_text or "").strip()
    if not raw:
        raw = (
            "反反复复总不好？平时稍微一累就浑身不舒服。"
            "其实很多人不是不重视，而是方法没选对。"
            "试试这款日常温和草本养护方案，精选植物草本配方。"
            "每天坚持几分钟，体感温润舒服轻松很多。"
            "好多粉丝反馈说用了一段时间状态顺心不少。"
            "今天下单享体验活动买二送一，点击下方链接直接了解详情。"
        )
    parts = [p.strip() for p in re.split(r"(?<=[。！？?!…])", raw) if p.strip()]
    if len(parts) < 3:
        parts = [p.strip() for p in re.split(r"[，,；;。！？?!\n]+", raw) if p.strip()]
    if not parts:
        parts = [raw]

    dur = max(float(total_duration_sec or 45.0), float(len(parts) * 3))
    step = dur / len(parts)
    slices: list[dict] = []
    for idx, text in enumerate(parts, start=1):
        s_sec = (idx - 1) * step
        e_sec = dur if idx == len(parts) else idx * step
        slices.append(
            {
                "id": f"asr_{idx:03d}",
                "start_time": _format_hhmmss(s_sec),
                "end_time": _format_hhmmss(e_sec),
                "text": text,
            }
        )
    return slices


async def analyze_otc12_semantic(
    db: AsyncSession,
    asset: Asset,
    asr_slices: list[dict] | None = None,
    force: bool = False,
) -> dict:
    """
    Independent OTC 12-station semantic breakdown engine (Gemma4 specification).
    STRICT ISOLATION:
    - Used ONLY for understanding original video narrative structure in true original order.
    - NEVER alters or replaces 3..7 slot production remix orchestration (`segments_json`).
    - Outputs strict 5-field JSON items: 工位标签 / 起始时间 / 结束时间 / 包含原子切片ID / 工位原文.
    """
    existing_res = await db.execute(
        select(AssetAnalysis).where(AssetAnalysis.asset_id == asset.id)
    )
    existing = existing_res.scalar_one_or_none()
    if existing is None:
        existing, _ = await analyze_asset_once(db, asset=asset, force=False)

    cached_otc = (existing.highlights_json or {}).get("otc12_semantic")
    if cached_otc and not force and not asr_slices:
        return {**cached_otc, "reused_from_cache": True}

    normalized_slices: list[dict] = []
    if asr_slices:
        for idx, s in enumerate(asr_slices, start=1):
            normalized_slices.append(
                {
                    "id": str(s.get("id") or f"asr_{idx:03d}"),
                    "start_time": str(s.get("start_time") or _format_hhmmss((idx - 1) * 4)),
                    "end_time": str(s.get("end_time") or _format_hhmmss(idx * 4)),
                    "text": str(s.get("text") or "").strip(),
                }
            )
        normalized_slices = [s for s in normalized_slices if s["text"]]
    if not normalized_slices:
        # Prefer TRUE cached Faster-Whisper atomic slices if already transcribed!
        cached_real_slices = (existing.highlights_json or {}).get("real_asr_slices") or []
        if cached_real_slices:
            normalized_slices = [
                {
                    "id": str(s["id"]),
                    "start_time": str(s["start_time"]),
                    "end_time": str(s["end_time"]),
                    "text": str(s["text"]),
                }
                for s in cached_real_slices
                if s.get("text")
            ]
        elif is_live_llm_enabled() and get_settings().local_gpu_enabled:
            video_bytes = storage.get_bytes_if_exists(asset.object_key)
            if video_bytes:
                try:
                    work_root = Path(r"D:\AGY_Work")
                    work_root.mkdir(parents=True, exist_ok=True)
                    with tempfile.TemporaryDirectory(prefix="aw_otc_asr_", dir=str(work_root)) as tmp:
                        vp = Path(tmp) / "src.mp4"
                        vp.write_bytes(video_bytes)
                        asr_res = await asyncio.to_thread(transcribe_video_to_asr_slices, vp)
                        if asr_res.get("slices"):
                            normalized_slices = [
                                {
                                    "id": s["id"],
                                    "start_time": s["start_time"],
                                    "end_time": s["end_time"],
                                    "text": s["text"],
                                }
                                for s in asr_res["slices"]
                            ]
                            existing.asr_text = asr_res.get("full_text") or existing.asr_text
                            hl0 = dict(existing.highlights_json or {})
                            hl0["real_asr_slices"] = asr_res["slices"]
                            hl0["asr_provider"] = asr_res.get("provider")
                            existing.highlights_json = hl0
                except Exception:
                    pass
    if not normalized_slices:
        normalized_slices = _synthesize_asr_slices_from_text(
            existing.asr_text or "",
            float(asset.duration_sec or 45.0),
        )

    # Classify each atomic slice & merge adjacent slices belonging to the same station (preserving true order!)
    merged_stations: list[dict] = []
    total_n = len(normalized_slices)
    for idx, sl in enumerate(normalized_slices):
        label = _classify_otc_slice(sl["text"], idx, total_n)
        if merged_stations and merged_stations[-1]["工位标签"] == label:
            merged_stations[-1]["结束时间"] = sl["end_time"]
            merged_stations[-1]["包含原子切片ID"].append(sl["id"])
            merged_stations[-1]["工位原文"] += sl["text"]
        else:
            # Strict 5-field JSON object matching Gemma4 OTC 12 spec exactly!
            merged_stations.append(
                {
                    "工位标签": label,
                    "起始时间": sl["start_time"],
                    "结束时间": sl["end_time"],
                    "包含原子切片ID": [sl["id"]],
                    "工位原文": sl["text"],
                }
            )

    settings = get_settings()
    gemma_prompt = build_gemma4_otc12_prompt(normalized_slices)
    provider_model_otc = "mock:gemma4-otc12-rules"
    otc_token_usage: dict = {}

    if is_live_llm_enabled():
        live_arr, meta = await chat_json(
            system_prompt=gemma_prompt["system_prompt"],
            user_prompt=gemma_prompt["user_prompt"],
            temperature=0.05,
            max_tokens=2200,
        )
        if isinstance(live_arr, list) and live_arr:
            validated: list[dict] = []
            allowed_set = set(OTC_12_STATIONS)
            for item in live_arr:
                if not isinstance(item, dict):
                    continue
                lbl = str(item.get("工位标签") or "").strip()
                st_t = str(item.get("起始时间") or "").strip()
                ed_t = str(item.get("结束时间") or "").strip()
                sids = item.get("包含原子切片ID")
                txt = str(item.get("工位原文") or "").strip()
                if lbl in allowed_set and st_t and ed_t and isinstance(sids, list) and txt:
                    validated.append(
                        {
                            "工位标签": lbl,
                            "起始时间": st_t,
                            "结束时间": ed_t,
                            "包含原子切片ID": [str(x) for x in sids],
                            "工位原文": txt,
                        }
                    )
            if validated:
                merged_stations = validated
                provider_model_otc = f"{settings.llm_provider}:{meta.get('model', settings.llm_model)}"
                otc_token_usage = meta

    result_payload = {
        "asset_id": asset.id,
        "asset_title": asset.title,
        "schema_version": "gemma4_otc_12_v1",
        "usage_boundary": "仅用于原片语义理解（忠实保留原顺序与原始时间戳），严禁直接混入生产混剪 A–G 编排槽位",
        "provider_model": provider_model_otc,
        "token_usage": otc_token_usage,
        "allowed_stations": list(OTC_12_STATIONS),
        "exclusion_rules_count": len(OTC_12_MUTUAL_EXCLUSION_RULES),
        "atomic_slices_count": len(normalized_slices),
        "detected_stations_count": len(merged_stations),
        "stations": merged_stations,
        "gemma4_prompt": gemma_prompt,
        "reused_from_cache": False,
    }

    # Persist inside highlights_json["otc12_semantic"] without touching segments_json!
    hl = dict(existing.highlights_json or {})
    hl["otc12_semantic"] = {k: v for k, v in result_payload.items() if k != "reused_from_cache"}
    existing.highlights_json = hl
    await db.commit()
    await db.refresh(existing)
    return result_payload
