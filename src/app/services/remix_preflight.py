from dataclasses import dataclass
import itertools
import random


SLOTS = ("01", "02", "03", "04", "05", "06", "07")
SLOT_LETTERS = ("A", "B", "C", "D", "E", "F", "G")
DEFAULT_MIN_TOTAL_DURATION_SEC = 100.0  # 1分40秒
DEFAULT_MAX_TOTAL_DURATION_SEC = 180.0  # 3分钟
PERMUTATION_MIN_TOTAL_DURATION_SEC = 90.0  # 1分30秒（自由排列混剪默认下限）
PERMUTATION_MAX_TOTAL_DURATION_SEC = 180.0  # 3分钟（自由排列混剪默认上限）
RECOMMENDED_CLIP_MIN_SEC = 15.0
RECOMMENDED_CLIP_MAX_SEC = 30.0

# 5 维画面差异化变异库（强制差异改造，严禁原片直接裸拼；其中「主体」为最大差异维度）
DIFF_DIMENSION_CATALOG: dict[str, dict] = {
    "subject": {
        "label": "人物主体",
        "is_max_diff": True,
        "variants": [
            "切换为 42 岁亲和力居家宝妈出镜实拍（自然素颜感、真诚分享气质）",
            "切换为 52 岁精干中年男士第一人称口播（稳重务实、生活化质感）",
            "切换为 34 岁职场白领女性室内近景出镜（干练清爽、快节奏沟通）",
            "切换为 58 岁精神矍铄银发长辈实景体验（真实亲切、高信任感）",
            "切换为双人生活对谈视角（子女给父母递产品，互动感强）",
        ],
    },
    "background": {
        "label": "背景环境",
        "is_max_diff": False,
        "variants": [
            "暖光现代原木客厅沙发区（柔和自然窗光、浅景深虚化）",
            "清晨阳光阳台茶桌实景（绿植点缀、高通透自然光）",
            "极简干净居家书房/办公桌前（清爽白墙+台灯轮廓光）",
            "温馨厨房餐桌旁生活场景（暖色调日常氛围）",
            "户外社区公园长椅/林荫步道（真实自然光、强生活代入感）",
        ],
    },
    "action": {
        "label": "动作交互",
        "is_max_diff": False,
        "variants": [
            "由静止口播改为边拆盒展示细节边自然手势讲解",
            "加入俯拍手部特写体验动作，随后切回中景微笑交流",
            "从坐姿切换为起身走动取物+特写展示产品质地",
            "加入对比手势（先轻揉不适部位再展示舒缓使用动作）",
            "改为边泡茶/整理桌面边自然开口切入，消除硬广感",
        ],
    },
    "clothing": {
        "label": "服装穿搭",
        "is_max_diff": False,
        "variants": [
            "米白色柔软针织开衫（柔和家居感，与背景拉开明度差）",
            "浅雾霾蓝棉麻衬衫（清爽干净、显肤色透亮）",
            "藏青色简约圆领卫衣（沉稳百搭、突出手部产品主体）",
            "燕麦色休闲居家套装（自然松弛、降低商业防备心）",
            "暖杏色立领薄外套（质感提档、适配换季场景）",
        ],
    },
    "age": {
        "label": "年龄段表现",
        "is_max_diff": False,
        "variants": [
            "30–35 岁轻熟职场人群视角（节奏明快、注重效率体验）",
            "40–48 岁家庭主力人群视角（理性务实、关注性价比与日常养护）",
            "50–60 岁中老年亲测视角（语速平稳清晰、细节交代扎实）",
            "26–30 岁年轻子女帮家人挑选视角（真诚种草、反差感强）",
        ],
    },
}

VISUAL_FILTERS = ("warm_clean", "cool_sharp", "vivid_ad")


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


def _build_diff_plan_for_permutation(
    perm_labels: list[str],
    perm_clips: tuple[ClipCandidate, ...],
    rng: random.Random,
    completely_different: bool,
    diff_min: int,
    diff_max: int,
    compliance_guardrails: list[str],
    combo_index: int,
) -> dict:
    """
    Build mandatory multi-element visual differentiation directives for a permutation.
    - NEVER raw-concat: always changes at least 2-3 visual dimensions (背景/主体/动作/衣服/年龄).
    - When `completely_different=True` (「完全不同」): forces `subject` (human subject swap) + ALL 5 dimensions
      while preserving the similar storyline & conversion rhythm!
    """
    all_dims = list(DIFF_DIMENSION_CATALOG.keys())
    if completely_different:
        chosen_dims = ["subject", "background", "action", "clothing", "age"]
    else:
        lo = max(2, min(diff_min, len(all_dims)))
        hi = max(lo, min(diff_max, len(all_dims)))
        k = rng.randint(lo, hi)
        chosen_dims = rng.sample(all_dims, k=k)
        # Ensure predictable readable order with subject first if chosen
        chosen_dims.sort(key=lambda d: all_dims.index(d))

    changed_dimensions: list[dict] = []
    for dim in chosen_dims:
        meta = DIFF_DIMENSION_CATALOG[dim]
        chosen_variant = rng.choice(meta["variants"])
        changed_dimensions.append(
            {
                "key": dim,
                "label": meta["label"],
                "is_max_diff": bool(meta["is_max_diff"]),
                "change_spec": chosen_variant,
            }
        )

    color_filter = VISUAL_FILTERS[combo_index % len(VISUAL_FILTERS)]
    diff_summary_str = "；".join(f"{d['label']}：{d['change_spec']}" for d in changed_dimensions)
    guardrail_block = (
        "【合规红线】" + " | ".join(compliance_guardrails[:4])
        if compliance_guardrails
        else "【合规红线】严禁绝对化疗效承诺、虚构新闻人物及渲染多年顽固病程。"
    )

    segment_directives: list[dict] = []
    for seg_idx, (lbl, clip) in enumerate(zip(perm_labels, perm_clips), start=1):
        seg_dims = changed_dimensions if completely_different else changed_dimensions
        seg_action = rng.choice(DIFF_DIMENSION_CATALOG["action"]["variants"]) if "action" in chosen_dims else "保持动作连贯微调机位角度"
        segment_directives.append(
            {
                "order": seg_idx,
                "clip_label": lbl,
                "asset_id": clip.asset_id,
                "asset_title": clip.title,
                "duration_sec": clip.duration_sec,
                "changed_labels": [d["label"] for d in seg_dims],
                "ai_redraw_prompt": (
                    f"[片段 {lbl} · #{clip.asset_id} {clip.title}] "
                    f"{'【完全不同模式：剧情与节奏相似、人物主体与视觉表现全面重构】' if completely_different else '【多元素差异重构：严禁原片直接裸拼】'}"
                    f"变化要点：{diff_summary_str}；本段运镜动作：{seg_action}。"
                ),
            }
        )

    seq_code = " → ".join(perm_labels)
    mode_tag = "完全不同（强制更换人物主体 + 5维全量重构，剧情相似表现完全不同）" if completely_different else f"多元素差异混剪（改变 {len(changed_dimensions)} 项视觉元素）"
    full_diff_prompt = (
        f"【排列顺序】{seq_code}（共 {len(perm_clips)} 段）\n"
        f"【差异模式】{mode_tag}\n"
        f"【必改画面维度】{diff_summary_str}\n"
        f"【滤镜与去重参数】FFmpeg 视觉色彩滤镜={color_filter}，重编码 H.264/AAC 去除源片元数据指纹。\n"
        f"{guardrail_block}"
    )

    return {
        "diff_mode": "completely_different" if completely_different else "multi_element_diff",
        "completely_different": completely_different,
        "subject_changed": "subject" in chosen_dims,
        "changed_dimension_keys": chosen_dims,
        "changed_dimensions": changed_dimensions,
        "color_filter": color_filter,
        "segment_directives": segment_directives,
        "full_diff_prompt": full_diff_prompt,
    }


def run_permutation_diff_remix(
    labeled_candidates: list[tuple[str, ClipCandidate]],
    requested_count: int = 5,
    min_segments: int = 3,
    max_segments: int | None = None,
    min_total_duration_sec: float = PERMUTATION_MIN_TOTAL_DURATION_SEC,
    max_total_duration_sec: float = PERMUTATION_MAX_TOTAL_DURATION_SEC,
    enforce_duration_guard: bool = True,
    enforce_same_product: bool = True,
    completely_different: bool = False,
    diff_dimensions_min: int = 2,
    diff_dimensions_max: int = 3,
    compliance_guardrails: list[str] | None = None,
    seed: int | None = None,
) -> dict:
    """
    Phase 6 Variable-Order Permutation + Mandatory Multi-Element Differentiation Engine:
    - Generates randomized order-sensitive permutations (e.g. ABC, BAC, CBA, ABCD...) from candidate pool A-G.
    - Enforces total duration inside 90s–180s (1m30s–3m00s) when clip durations are known.
    - Enforces strict same-product consistency & zero duplicate fingerprints inside any single output.
    - NEVER raw-concats: attaches 2–3 changed visual elements (背景/主体/动作/衣服/年龄) per combo,
      or forces full 5-dim + human subject swap when `completely_different=True`.
    """
    warnings: list[str] = []
    errors: list[str] = []

    if len(labeled_candidates) < min_segments:
        errors.append(
            f"自由排列混剪至少需要 {min_segments} 个候选片段（当前仅选择了 {len(labeled_candidates)} 个）。"
        )

    effective_max = min(max_segments or len(labeled_candidates), len(labeled_candidates), 7)
    effective_min = min(min_segments, effective_max) if effective_max > 0 else min_segments

    distinct_products = {
        c.product_name.strip()
        for _, c in labeled_candidates
        if c.product_name and c.product_name.strip()
    }
    if enforce_same_product and len(distinct_products) > 1:
        warnings.append(
            f"候选池包含多个产品（{' / '.join(sorted(distinct_products))}），系统将自动拦截不同产品的串品排列。"
        )

    if errors:
        return {
            "ok": False,
            "errors": errors,
            "warnings": warnings,
            "requested_count": requested_count,
            "generated_count": 0,
            "completely_different": completely_different,
            "min_total_duration_sec": min_total_duration_sec,
            "max_total_duration_sec": max_total_duration_sec,
            "duration_rejected_count": 0,
            "product_mismatch_rejected_count": 0,
            "combinations": [],
        }

    rng = random.Random(seed)
    guardrails = list(compliance_guardrails or [])

    selected_perms: list[tuple[list[str], tuple[ClipCandidate, ...], float | None]] = []
    seen_order_fps: set[tuple[str, ...]] = set()
    duration_rejected = 0
    product_rejected = 0

    def _same_product_ok(clips: tuple[ClipCandidate, ...]) -> bool:
        if not enforce_same_product:
            return True
        prods = {c.product_name.strip() for c in clips if c.product_name and c.product_name.strip()}
        return len(prods) <= 1

    def _calc_dur(clips: tuple[ClipCandidate, ...]) -> float | None:
        if all(c.duration_sec is not None for c in clips):
            return round(sum(float(c.duration_sec or 0.0) for c in clips), 1)
        return None

    def _try_accept(seq: tuple[tuple[str, ClipCandidate], ...]) -> bool:
        nonlocal duration_rejected, product_rejected
        clips = tuple(item[1] for item in seq)
        fps = tuple(c.content_fingerprint for c in clips)
        # Zero intra-video duplicates
        if len(set(fps)) < len(clips):
            return False
        # Unique permutation order (ABC != BAC != CBA)
        if fps in seen_order_fps:
            return False
        if not _same_product_ok(clips):
            product_rejected += 1
            return False
        total_dur = _calc_dur(clips)
        if enforce_duration_guard and total_dur is not None:
            if not (min_total_duration_sec <= total_dur <= max_total_duration_sec):
                duration_rejected += 1
                return False
        seen_order_fps.add(fps)
        selected_perms.append(([item[0] for item in seq], clips, total_dur))
        return True

    # Collect valid permutation lengths (prefer spreading across lengths when multiple lengths fit 90s-180s)
    lengths = list(range(effective_min, effective_max + 1))
    # Build candidate pool via deterministic shuffle for small pools or randomized sampling for large pools
    if len(labeled_candidates) <= 7:
        all_candidates_seq: list[tuple[tuple[str, ClipCandidate], ...]] = []
        for k in lengths:
            all_candidates_seq.extend(itertools.permutations(labeled_candidates, k))
        rng.shuffle(all_candidates_seq)
        for seq in all_candidates_seq:
            _try_accept(seq)
            if len(selected_perms) >= requested_count:
                break
    else:
        max_attempts = max(requested_count * 300, 15000)
        for _ in range(max_attempts):
            k = rng.choice(lengths)
            seq = tuple(rng.sample(labeled_candidates, k))
            _try_accept(seq)
            if len(selected_perms) >= requested_count:
                break

    if product_rejected > 0:
        warnings.append(f"同产品硬校验已拦截 {product_rejected} 个串品排列组合。")
    if duration_rejected > 0:
        warnings.append(
            f"时长守卫已过滤 {duration_rejected} 个总时长不在 {int(min_total_duration_sec)}s–{int(max_total_duration_sec)}s（1分30秒～3分钟）内的排列。"
        )
    if len(selected_perms) == 0:
        if product_rejected > 0 and duration_rejected == 0:
            errors.append("所有候选排列均存在不同产品混拼，请确保候选片段属于同一个产品！")
        elif duration_rejected > 0:
            errors.append(
                f"当前候选片段长度无法在 {effective_min}–{effective_max} 段内凑出 {int(min_total_duration_sec)}s–{int(max_total_duration_sec)}s 总时长，"
                "请增加更多候选片段或调整时长区间。"
            )
        else:
            errors.append("候选片段去重后不足以生成有效无重复排列，请补充不同源片段。")
    elif len(selected_perms) < requested_count:
        warnings.append(
            f"在保持排列唯一、同产品一致及 {int(min_total_duration_sec)}s–{int(max_total_duration_sec)}s 时长约束下，"
            f"当前候选池共抽出 {len(selected_perms)} 条（目标 {requested_count} 条）。"
        )

    combinations: list[dict] = []
    for idx, (labels, clips, total_dur) in enumerate(selected_perms):
        diff_plan = _build_diff_plan_for_permutation(
            perm_labels=labels,
            perm_clips=clips,
            rng=rng,
            completely_different=completely_different,
            diff_min=diff_dimensions_min,
            diff_max=diff_dimensions_max,
            compliance_guardrails=guardrails,
            combo_index=idx,
        )
        prods = [c.product_name.strip() for c in clips if c.product_name and c.product_name.strip()]
        combinations.append(
            {
                "variant_index": idx + 1,
                "sequence_labels": labels,
                "sequence_code": " → ".join(labels),
                "segment_count": len(clips),
                "asset_ids": [c.asset_id for c in clips],
                "asset_titles": [c.title for c in clips],
                "total_duration_sec": total_dur,
                "product_name": prods[0] if prods else None,
                **diff_plan,
            }
        )

    return {
        "ok": len(combinations) > 0 and not errors,
        "errors": errors,
        "warnings": warnings,
        "requested_count": requested_count,
        "generated_count": len(combinations),
        "completely_different": completely_different,
        "min_total_duration_sec": min_total_duration_sec,
        "max_total_duration_sec": max_total_duration_sec,
        "duration_rejected_count": duration_rejected,
        "product_mismatch_rejected_count": product_rejected,
        "combinations": combinations,
    }
