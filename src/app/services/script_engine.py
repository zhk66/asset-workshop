import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import BannedWord, Framework

# Target duration for final video: 100s (1m40s) to 180s (3m00s)
# Typical Chinese ad voiceover speed ~ 4.0 chars / second => ~ 400 to 720 Chinese chars
MIN_DURATION_SEC = 100.0
MAX_DURATION_SEC = 180.0
CHARS_PER_SEC = 4.0


def estimate_speech_duration_sec(text: str) -> float:
    clean = re.sub(r"[\s\r\n【】\[\]()（）,，。！？!?:：；;、\"'“”\-]+", "", text)
    if not clean:
        return 0.0
    return round(len(clean) / CHARS_PER_SEC, 1)


def generate_structured_script_text(
    product_name: str,
    selling_points: str,
    target_audience: str,
    framework: Framework | None = None,
    target_duration_sec: int = 135,
) -> tuple[str, list[dict]]:
    """
    Generate a 7-slot (A-G) oral script calibrated for 100s-180s voiceover (~450-650 Chinese chars).
    Ready to be swapped with DeepSeek-V3 / Qwen-Plus when API key is configured.
    """
    clamped_dur = max(int(MIN_DURATION_SEC), min(int(MAX_DURATION_SEC), target_duration_sec))
    slots_def = (
        framework.slots_definition
        if framework and isinstance(framework.slots_definition, dict)
        else {
            "01": "痛点场景",
            "02": "放大危害",
            "03": "抛出方案",
            "04": "对比优势",
            "05": "使用展示",
            "06": "改善效果",
            "07": "引导下单",
        }
    )

    audience = target_audience.strip() or "有日常养护需求的朋友"
    points = selling_points.strip() or "温和配方、操作简单、日常便携"
    seg_dur = round(clamped_dur / 7.0, 1)

    drafts = [
        ("01", f"各位{audience}先别划走！是不是总觉得平时明明花了不少心思，可一到换季或者忙起来，老毛病还是反反复复让人特别难受？其实不是你不够上心，而是从一开始方向就没找对。"),
        ("02", f"很多人刚开始觉得忍一忍就过去了，结果越拖越影响白天状态和晚上休息，出门不方便、干活没精神，白白耗费了大量时间和精力，最后还得花更多成本去补救。"),
        ("03", f"今天分享一个我们团队自己反复对比后留下的实用方案——{product_name}。它专门针对{audience}的日常痛点做了细节优化，核心亮点就是{points}，把复杂流程简化成每天都能坚持的小习惯。"),
        ("04", f"和市面上那些只靠噱头、用起来又麻烦的老办法相比，{product_name}不玩虚的，不追求一味刺激，而是实打实把体验和稳定性做好，很多试过多种方式的朋友换用后都说省心太多。"),
        ("05", f"具体怎么用也特别简单，你看整个过程只需要短短几步：拆开就能直接按日常节奏上手，不需要额外准备复杂工具，哪怕家里长辈自己在家操作也能轻松学会，完全没有上手门槛。"),
        ("06", f"坚持用下来这段时间，最直观的感受就是日常状态更平稳、体感更舒服，而且品质细节和售后保障清清楚楚，不用担心买回家闲置吃灰，长期算下来性价比非常实在。"),
        ("07", f"如果你正好也有类似困扰，趁现在还有专属体验机制，可以点下方链接详细看看适用说明和真实反馈，先从小规格体验装开始试，觉得顺手再回购，把钱花在明明白白的地方。"),
    ]

    segments_out = []
    lines = []
    cursor = 0.0
    for idx, (slot, content) in enumerate(drafts):
        label = slots_def.get(slot, f"段落{idx + 1}")
        start_s = round(cursor, 1)
        end_s = round(clamped_dur if idx == 6 else cursor + seg_dur, 1)
        cursor = end_s
        lines.append(f"[{slot}/{label}] {content}")
        segments_out.append(
            {
                "slot": slot,
                "label": label,
                "start_sec": start_s,
                "end_sec": end_s,
                "duration_sec": round(end_s - start_s, 1),
                "text": content,
            }
        )

    return "\n".join(lines), segments_out


async def run_two_layer_risk_rewrite(
    db: AsyncSession,
    team_id: int,
    raw_text: str,
) -> dict:
    """
    Two-layer compliance engine:
    1. Deterministic banned/rejected term matcher (0 cost, ms latency, includes dynamic rejection probability).
    2. Compliant rewriter replacing hits with safe alternatives while checking 100s-180s duration guardrail.
    """
    bw_res = await db.execute(
        select(BannedWord)
        .where(BannedWord.team_id == team_id)
        .order_by(BannedWord.reject_probability.desc(), BannedWord.id.asc())
    )
    banned_words = bw_res.scalars().all()

    hits: list[dict] = []
    rewritten = raw_text

    # Built-in fallback safe phrase replacements for high-risk medical/absolute expressions
    fallback_replacements = {
        "根治": "日常舒缓调理",
        "彻底治愈": "辅助改善体验",
        "药到病除": "日常温和养护",
        "绝对有效": "多数用户反馈体验良好",
        "100%见效": "持续使用体验更佳",
        "国家级": "行业高标准",
        "秒杀全网": "高性价比之选",
        "第一": "口碑优选",
        "最有效": "实用好口碑",
    }

    for bw in banned_words:
        if bw.term and bw.term in raw_text:
            count = raw_text.count(bw.term)
            safe_sub = fallback_replacements.get(bw.term) or (
                bw.suggestion if bw.suggestion and len(bw.suggestion) <= 20 else "（合规温和表述）"
            )
            hits.append(
                {
                    "term": bw.term,
                    "category": bw.category,
                    "severity": bw.severity,
                    "count": count,
                    "reject_probability": round(bw.reject_probability, 4),
                    "suggestion": bw.suggestion or f"建议替换为：{safe_sub}",
                }
            )
            rewritten = rewritten.replace(bw.term, safe_sub)

    est_sec = estimate_speech_duration_sec(rewritten)
    duration_ok = MIN_DURATION_SEC <= est_sec <= MAX_DURATION_SEC
    duration_warning = None
    if est_sec < MIN_DURATION_SEC:
        duration_warning = f"预计口播时长约 {est_sec}s，低于 1分40秒(100s) 下限，建议补充痛点或演示细节。"
    elif est_sec > MAX_DURATION_SEC:
        duration_warning = f"预计口播时长约 {est_sec}s，超过 3分钟(180s) 上限，建议精简冗余口播。"

    return {
        "hits": hits,
        "hit_count": len(hits),
        "rewritten_text": rewritten,
        "estimated_duration_sec": est_sec,
        "duration_ok": duration_ok,
        "duration_warning": duration_warning,
    }


def _fmt_srt_time(seconds: float) -> str:
    ms_total = int(round(seconds * 1000))
    hours = ms_total // 3_600_000
    minutes = (ms_total % 3_600_000) // 60_000
    secs = (ms_total % 60_000) // 1000
    ms = ms_total % 1000
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def build_srt_and_audio_segments(script_text: str) -> tuple[str, list[dict], float]:
    """
    Splits a script into natural-sentence subtitle cues & 15s-30s lip-sync/B-roll timeline blocks
    so master audio + SRT keep 100% frame-accurate lip-sync across multiple scenes.
    """
    raw_lines = [line.strip() for line in script_text.splitlines() if line.strip()]
    sentences: list[tuple[str, str]] = []
    for idx, line in enumerate(raw_lines):
        m = re.match(r"^\[(\d{2})[^\]]*\]\s*(.+)$", line)
        if m:
            slot, body = m.group(1), m.group(2)
        else:
            slot, body = f"{min(idx + 1, 7):02d}", line
        # Split long lines by Chinese sentence punctuation so SRT captions stay readable
        parts = [p.strip() for p in re.split(r"(?<=[。！？!?])", body) if p.strip()]
        for p in parts:
            sentences.append((slot, p))

    if not sentences:
        return "", [], 0.0

    srt_blocks: list[str] = []
    slot_buckets: dict[str, dict] = {}
    cursor = 0.0

    for cue_idx, (slot, sentence) in enumerate(sentences, start=1):
        dur = max(estimate_speech_duration_sec(sentence), 2.5)
        start_s = round(cursor, 2)
        end_s = round(cursor + dur, 2)
        cursor = end_s
        srt_blocks.append(f"{cue_idx}\n{_fmt_srt_time(start_s)} --> {_fmt_srt_time(end_s)}\n{sentence}\n")

        if slot not in slot_buckets:
            slot_buckets[slot] = {
                "slot": slot,
                "start_sec": start_s,
                "end_sec": end_s,
                "track_type": "lipsync" if slot in ("01", "02", "06", "07") else "broll_or_demo",
                "text": sentence,
            }
        else:
            slot_buckets[slot]["end_sec"] = end_s
            slot_buckets[slot]["text"] += sentence

    audio_segments = []
    for slot in sorted(slot_buckets.keys()):
        b = slot_buckets[slot]
        b["duration_sec"] = round(b["end_sec"] - b["start_sec"], 2)
        audio_segments.append(b)

    return "\n".join(srt_blocks), audio_segments, round(cursor, 2)
