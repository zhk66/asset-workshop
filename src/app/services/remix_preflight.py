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
    product_name: str | None = None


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
    enforce_same_product: bool = True,
    min_active_slots: int = 3,
) -> dict:
    """
    Flexible N-slot (3..7 slots) modular remix pre-flight planner:
    1. Supports arbitrary 3, 4, 5, 6, or 7 active non-empty slots (not forced to all 7!).
    2. STRICT SAME-PRODUCT CHECK: every clip inside the same output video MUST belong to the
       exact same product (`product_name`). Mixing different products is hard-blocked!
    3. Detects cross-slot duplicate content fingerprints (MD5) and prevents same clip appearing twice.
    4. Enforces final total duration guardrail (100s ~ 180s) when clip durations are known.
    5. Strictly enforces `min_hamming_distance` — NEVER silently lowers the constraint.
    """
    warnings: list[str] = []
    errors: list[str] = []

    active_slots = tuple(s for s in SLOTS if slot_candidates.get(s))
    if len(active_slots) < min_active_slots:
        errors.append(
            f"混剪至少需要选择 {min_active_slots} 个播放位置（当前仅配置了 {len(active_slots)} 个：{', '.join(active_slots) or '无'}）"
        )

    effective_hamming = min_hamming_distance
    if active_slots and min_hamming_distance > len(active_slots):
        errors.append(
            f"汉明距离要求（{min_hamming_distance}）大于当前参与混剪的段数（{len(active_slots)} 段），请调小汉明距离或增加槽位。"
        )

    fp_to_slots: dict[str, list[str]] = {}
    unverified_assets: list[str] = []
    out_of_range_clips: list[str] = []
    distinct_products: set[str] = set()

    for slot in active_slots:
        for c in slot_candidates.get(slot, []):
            fp_to_slots.setdefault(c.content_fingerprint, []).append(slot)
            if not c.rights_verified:
                unverified_assets.append(f"{slot}位:{c.title}(#{c.asset_id})")
            if c.duration_sec is not None and not (RECOMMENDED_CLIP_MIN_SEC <= c.duration_sec <= RECOMMENDED_CLIP_MAX_SEC):
                out_of_range_clips.append(f"{slot}位:{c.title}({c.duration_sec:.0f}s)")
            if c.product_name and c.product_name.strip():
                distinct_products.add(c.product_name.strip())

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
        warnings.append(f"以下候选片段不在建议的 15s–30s 区间内：{', '.join(out_of_range_clips[:5])}")
    if enforce_same_product and len(distinct_products) > 1:
        warnings.append(
            f"候选池中包含多个产品（{' / '.join(sorted(distinct_products))}），同产品硬校验将自动拦截串品组合。"
        )

    if errors:
        return {
            "ok": False,
            "errors": errors,
            "warnings": warnings,
            "active_slots": list(active_slots),
            "cross_slot_duplicates": cross_slot_duplicates,
            "requested_count": requested_count,
            "min_hamming_distance": effective_hamming,
            "min_total_duration_sec": min_total_duration_sec,
            "max_total_duration_sec": max_total_duration_sec,
            "duration_rejected_count": 0,
            "product_mismatch_rejected_count": 0,
            "generated_count": 0,
            "combinations": [],
        }

    pools = [slot_candidates[s] for s in active_slots]
    total_space = 1
    for p in pools:
        total_space *= len(p)

    rng = random.Random(seed)
    selected: list[tuple[ClipCandidate, ...]] = []
    selected_fps: list[tuple[str, ...]] = []
    duration_rejected = 0
    product_rejected = 0

    def _combo_total_duration(combo: tuple[ClipCandidate, ...]) -> float | None:
        if all(c.duration_sec is not None for c in combo):
            return round(sum(float(c.duration_sec or 0.0) for c in combo), 1)
        return None

    def _same_product_ok(combo: tuple[ClipCandidate, ...]) -> bool:
        if not enforce_same_product:
            return True
        prods = {c.product_name.strip() for c in combo if c.product_name and c.product_name.strip()}
        return len(prods) <= 1

    def _accept_combo(combo: tuple[ClipCandidate, ...]) -> bool:
        nonlocal duration_rejected, product_rejected
        fps = tuple(c.content_fingerprint for c in combo)
        if len(set(fps)) < len(active_slots):
            return False
        if not _same_product_ok(combo):
            product_rejected += 1
            return False
        total_dur = _combo_total_duration(combo)
        if enforce_duration_guard and total_dur is not None:
            if not (min_total_duration_sec <= total_dur <= max_total_duration_sec):
                duration_rejected += 1
                return False
        if all(hamming_distance(fps, existing) >= effective_hamming for existing in selected_fps):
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

    if product_rejected > 0:
        warnings.append(f"同产品硬校验已拦截 {product_rejected} 个混入不同产品的串品组合。")
    if duration_rejected > 0:
        warnings.append(
            f"时长守卫已过滤 {duration_rejected} 个总时长不在 {int(min_total_duration_sec)}s–{int(max_total_duration_sec)}s（1分40秒~3分钟）区间内的组合。"
        )
    if len(selected) == 0 and product_rejected > 0:
        errors.append("所有候选组合均存在不同产品混拼，请确保参与同一条视频混剪的所有片段属于同一个产品！")

    if len(selected) < requested_count and not errors:
        warnings.append(
            f"在严格保持汉明距离 ≥ {effective_hamming}（不暗降约束）、同产品一致及总时长合规的前提下，"
            f"当前候选池最多只能生成 {len(selected)} 条（目标 {requested_count} 条），请补充候选素材或减少数量。"
        )

    combinations = []
    for combo in selected:
        item: dict = {slot: combo[idx].asset_id for idx, slot in enumerate(active_slots)}
        dur = _combo_total_duration(combo)
        if dur is not None:
            item["total_duration_sec"] = dur
        prods = [c.product_name.strip() for c in combo if c.product_name and c.product_name.strip()]
        if prods:
            item["product_name"] = prods[0]
        combinations.append(item)

    return {
        "ok": len(selected) > 0 and not errors,
        "errors": errors,
        "warnings": warnings,
        "active_slots": list(active_slots),
        "cross_slot_duplicates": cross_slot_duplicates,
        "requested_count": requested_count,
        "min_hamming_distance": effective_hamming,
        "min_total_duration_sec": min_total_duration_sec,
        "max_total_duration_sec": max_total_duration_sec,
        "duration_rejected_count": duration_rejected,
        "product_mismatch_rejected_count": product_rejected,
        "generated_count": len(combinations),
        "combinations": combinations,
    }
