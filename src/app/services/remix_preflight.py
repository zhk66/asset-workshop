from dataclasses import dataclass
import itertools
import random


SLOTS = ("01", "02", "03", "04", "05", "06", "07")


@dataclass(frozen=True)
class ClipCandidate:
    asset_id: int
    title: str
    content_fingerprint: str  # file_md5 or fallback "asset:<id>"
    rights_verified: bool = True


def hamming_distance(seq_a: tuple[str, ...], seq_b: tuple[str, ...]) -> int:
    return sum(1 for a, b in zip(seq_a, seq_b) if a != b)


def run_remix_preflight(
    slot_candidates: dict[str, list[ClipCandidate]],
    requested_count: int,
    min_hamming_distance: int,
    seed: int | None = None,
) -> dict:
    """
    Pre-flight check & strict Hamming-distance combination planner for A-G (01-07) remixing:
    1. Checks all 7 slots have at least 1 candidate.
    2. Detects cross-slot duplicate content fingerprints (by MD5, not just filename!) and prevents
       the same video clip from appearing twice inside a single output video.
    3. Flags unverified copyright/authorization clips.
    4. Strictly enforces `min_hamming_distance` — NEVER silently lowers the constraint.
    """
    warnings: list[str] = []
    errors: list[str] = []

    missing_slots = [s for s in SLOTS if not slot_candidates.get(s)]
    if missing_slots:
        errors.append(f"以下播放位置缺少候选素材：{', '.join(missing_slots)}")

    # Detect cross-slot duplicate content fingerprints & rights issues
    fp_to_slots: dict[str, list[str]] = {}
    unverified_assets: list[str] = []
    for slot in SLOTS:
        for c in slot_candidates.get(slot, []):
            fp_to_slots.setdefault(c.content_fingerprint, []).append(slot)
            if not c.rights_verified:
                unverified_assets.append(f"{slot}位:{c.title}(#{c.asset_id})")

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

    if errors:
        return {
            "ok": False,
            "errors": errors,
            "warnings": warnings,
            "cross_slot_duplicates": cross_slot_duplicates,
            "requested_count": requested_count,
            "min_hamming_distance": min_hamming_distance,
            "generated_count": 0,
            "combinations": [],
        }

    # Build valid combinations (no duplicate content fingerprint inside a single output video)
    pools = [slot_candidates[s] for s in SLOTS]
    total_space = 1
    for p in pools:
        total_space *= len(p)

    rng = random.Random(seed)
    selected: list[tuple[ClipCandidate, ...]] = []
    selected_fps: list[tuple[str, ...]] = []

    if total_space <= 50000:
        all_combos = list(itertools.product(*pools))
        rng.shuffle(all_combos)
        for combo in all_combos:
            fps = tuple(c.content_fingerprint for c in combo)
            if len(set(fps)) < len(SLOTS):
                continue  # Never allow same video twice in one output!
            if all(hamming_distance(fps, existing) >= min_hamming_distance for existing in selected_fps):
                selected.append(combo)
                selected_fps.append(fps)
                if len(selected) >= requested_count:
                    break
    else:
        # Monte Carlo sampling for huge search spaces (strictly honoring Hamming constraint)
        max_attempts = max(requested_count * 200, 10000)
        for _ in range(max_attempts):
            combo = tuple(rng.choice(p) for p in pools)
            fps = tuple(c.content_fingerprint for c in combo)
            if len(set(fps)) < len(SLOTS):
                continue
            if all(hamming_distance(fps, existing) >= min_hamming_distance for existing in selected_fps):
                selected.append(combo)
                selected_fps.append(fps)
                if len(selected) >= requested_count:
                    break

    if len(selected) < requested_count:
        warnings.append(
            f"在严格保持汉明距离 ≥ {min_hamming_distance}（不暗降约束）且单条成片不重复的前提下，"
            f"当前候选池最多只能生成 {len(selected)} 条（目标 {requested_count} 条），请补充候选素材或减少数量。"
        )

    combinations = [
        {slot: combo[idx].asset_id for idx, slot in enumerate(SLOTS)}
        for combo in selected
    ]

    return {
        "ok": len(selected) > 0,
        "errors": errors,
        "warnings": warnings,
        "cross_slot_duplicates": cross_slot_duplicates,
        "requested_count": requested_count,
        "min_hamming_distance": min_hamming_distance,
        "generated_count": len(combinations),
        "combinations": combinations,
    }
