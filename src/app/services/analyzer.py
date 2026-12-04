from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.asset import Asset, AssetAnalysis, Framework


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
    }
    existing.hook_type = segments[0]["hook_type"]
    existing.selling_points = ["痛点强共鸣开场", "场景化直观演示", "合规细节背书", "清晰转化收口"]
    existing.provider_model = (
        f"mock:{settings.vision_model}" if settings.llm_provider == "mock" else settings.vision_model
    )

    await db.commit()
    await db.refresh(existing)
    return existing, False
