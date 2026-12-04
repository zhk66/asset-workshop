from dataclasses import dataclass
import itertools
import random


SLOTS = ("01", "02", "03", "04", "05", "06", "07")
DEFAULT_MIN_TOTAL_DURATION_SEC = 100.0  # 1分40秒
DEFAULT_MAX_TOTAL_DURATION_SEC = 180.0  # 3分钟
RECOMMENDED_CLIP_MIN_SEC = 15.0
RECOMMENDED_CLIP_MAX_SEC = 30.0


@dataclass(frozen=True)
class ClipCandidate:
    asset_id: int
    title: str
    content_fingerprint: str  # file_md5 or fallback "asset:<id>"
    rights_verified: bool = True
    duration_sec: float | None = None


def hamming_distance(seq_a: tuple[str, ...], seq_b: tuple[str, ...]) -> int:
    return sum(1 for a, b in zip(seq_a, seq_b) if a != b)


def run_remix_preflight(
    slot_candidates: dict[str, list[ClipCandidate]],
    requested_count: int,
    min_hamming_distance: int,
    seed: int | None = None,
    min_total_duration_sec: float = DEFAULT_MIN_TOTAL_DURATION_SEC,
    max_total_duration_sec: float = DEFAULT_MAX_TOTAL_DURATION_SEC,
    enforce_duration_guard: bool = True,
) -> dict:
    """
    Pre-flight check & strict Hamming-distance combination planner for A-G (01-07) remixing:
    1. Checks all 7 slots have at least 1 candidate.
    2. Detects cross-slot duplicate content fingerprints (by MD5, not filename!) and prevents
       the same video clip from appearing twice inside a single output video.
    3. Flags unverified copyright/authorization clips and clips outside 15s-30s guideline.
    4. Enforces final total duration guardrail (100s ~ 180s) whenever clip durations are known.
    5. Strictly enforces `min_hamming_distance` — NEVER silently lowers the constraint.
    """
    warnings: list[str] = []
    errors: list[str] = []

    missing_slots = [s for s in SLOTS if not slot_candidates.get(s)]
    if missing_slots:
        errors.append(f"以下播放位置缺少候选素材：{', '.join(missing_slots)}")

    fp_to_slots: dict[str, list[str]] = {}
    unverified_assets: list[str] = []
    out_of_range_clips: list[str] = []

    for slot in SLOTS:
        for c in slot_candidates.get(slot, []):
            fp_to_slots.setdefault(c.content_fingerprint, []).append(slot)
            if not c.rights_verified:
                unverified_assets.append(f"{slot}位:{c.title}(#{c.asset_id})")
            if c.duration_sec is not None and not (RECOMMENDED_CLIP_MIN_SEC <= c.duration_sec <= RECOMMENDED_CLIP_MAX_SEC):
                out_of_range_clips.append(f"{slot}位:{c.title}({c.duration_sec:.0f}s)")

    cross_slot_duplicates = [
        {"fingerprint": fp, "slots": sorted(set(slots))}
        for fp, slots in fp_to_slots.items()
        if len(set(slots)) > 1
    ]
    if cross_slot_duplicates:
        warnings.append(
            f"检测到 {len(cross_slot_duplicates)} 组同源素材跨槽位引用，系统将自动禁止同一条成片内重复抽中相同画面"
        )
    if unverified_assets:
        warnings.append(f"以下素材尚未确认版权/肖像授权：{', '.join(unverified_assets[:5])}")
    if out_of_range_clips:
        warnings.append(
            f"以下候选片段不在建议的 15s–30s 区间内：{', '.join(out_of_range_clips[:5])}"
        )

    if errors:
        return {
            "ok": False,
            "errors": errors,
            "warnings": warnings,
            "cross_slot_duplicates": cross_slot_duplicates,
            "requested_count": requested_count,
            "min_hamming_distance": min_hamming_distance,
            "min_total_duration_sec": min_total_duration_sec,
            "max_total_duration_sec": max_total_duration_sec,
            "duration_rejected_count": 0,
            "generated_count": 0,
            "combinations": [],
        }

    pools = [slot_candidates[s] for s in SLOTS]
    total_space = 1
    for p in pools:
        total_space *= len(p)

    rng = random.Random(seed)
    selected: list[tuple[ClipCandidate, ...]] = []
    selected_fps: list[tuple[str, ...]] = []
    duration_rejected = 0

    def _combo_total_duration(combo: tuple[ClipCandidate, ...]) -> float | None:
        if all(c.duration_sec is not None for c in combo):
            return round(sum(float(c.duration_sec or 0.0) for c in combo), 1)
        return None

    def _accept_combo(combo: tuple[ClipCandidate, ...]) -> bool:
        nonlocal duration_rejected
        fps = tuple(c.content_fingerprint for c in combo)
        if len(set(fps)) < len(SLOTS):
            return False
        total_dur = _combo_total_duration(combo)
        if enforce_duration_guard and total_dur is not None:
            if not (min_total_duration_sec <= total_dur <= max_total_duration_sec):
                duration_rejected += 1
                return False
        if all(hamming_distance(fps, existing) >= min_hamming_distance for existing in selected_fps):
            selected.append(combo)
            selected_fps.append(fps)
            return True
        return False

    if total_space <= 50000:
        all_combos = list(itertools.product(*pools))
        rng.shuffle(all_combos)
        for combo in all_combos:
            _accept_combo(combo)
            if len(selected) >= requested_count:
                break
    else:
        max_attempts = max(requested_count * 250, 12000)
        for _ in range(max_attempts):
            combo = tuple(rng.choice(p) for p in pools)
            _accept_combo(combo)
            if len(selected) >= requested_count:
                break

    if duration_rejected > 0:
        warnings.append(
            f"时长守卫已过滤 {duration_rejected} 个总时长不在 {int(min_total_duration_sec)}s–{int(max_total_duration_sec)}s（1分40秒~3分钟）区间内的组合。"
        )

    if len(selected) < requested_count:
        warnings.append(
            f"在严格保持汉明距离 ≥ {min_hamming_distance}（不暗降约束）、单条不重复及总时长合规的前提下，"
            f"当前候选池最多只能生成 {len(selected)} 条（目标 {requested_count} 条），请补充候选素材或减少数量。"
        )

    combinations = []
    for combo in selected:
        item: dict = {slot: combo[idx].asset_id for idx, slot in enumerate(SLOTS)}
        dur = _combo_total_duration(combo)
        if dur is not None:
            item["total_duration_sec"] = dur
        combinations.append(item)

    return {
        "ok": len(selected) > 0,
        "errors": errors,
        "warnings": warnings,
        "cross_slot_duplicates": cross_slot_duplicates,
        "requested_count": requested_count,
        "min_hamming_distance": min_hamming_distance,
        "min_total_duration_sec": min_total_duration_sec,
        "max_total_duration_sec": max_total_duration_sec,
        "duration_rejected_count": duration_rejected,
        "generated_count": len(combinations),
        "combinations": combinations,
    }
