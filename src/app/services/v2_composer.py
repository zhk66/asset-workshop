"""
Phase V2-M2 Core Media & Remix Engine:
1. Operator-isolated ABC even-bucket random split (remainder priority: A first, then B).
2. Shuffled-order ABC remix planner with mandatory editor-specified count & <=180s (3 min) discard-and-redraw guard.
3. Shared B-roll 4-layer safe deduplication (default reverse=True, NEVER hflips packaging text, zero distortion).
4. Unified 1080p 4-layer ad video compositor:
   - Strictly aspect-ratio-preserving 1080x1920 (no stretching / warping)
   - Oral-only top promotional banner (uploaded PNG OR Pillow 2-line yellow/red rendered PNG)
   - Mandatory bottom fixed product compliance PNG overlay
   - Safe-zone yellow bold black-outline ASS subtitles (never overlaps bottom disclaimer)
   - Categorized BGM mixing + fresh MD5
"""
from itertools import permutations
from pathlib import Path
import random
import subprocess
from typing import Any

from app.services.media_ffmpeg import FILTER_PRESETS, probe_media_file, resolve_media_bin


def split_clips_into_abc_buckets(
    clips: list[dict[str, Any]],
    seed: int | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """
    Randomly and evenly split clips into A / B / C buckets.
    Exact remainder rule:
      - remainder == 1 -> +1 to A
      - remainder == 2 -> +1 to A, +1 to B
    Example: 15 -> 5/5/5; 16 -> 6/5/5; 20 -> 7/7/6.
    """
    shuffled = list(clips)
    rng = random.Random(seed)
    rng.shuffle(shuffled)

    n = len(shuffled)
    q, r = divmod(n, 3)
    size_a = q + (1 if r >= 1 else 0)
    size_b = q + (1 if r >= 2 else 0)

    return {
        "A": shuffled[:size_a],
        "B": shuffled[size_a : size_a + size_b],
        "C": shuffled[size_a + size_b :],
    }


def plan_abc_shuffled_remix(
    clips: list[dict[str, Any]],
    target_count: int,
    max_total_duration_sec: float = 180.0,
    allow_shuffle_order: bool = True,
    seed: int | None = None,
) -> dict[str, Any]:
    """
    Plan `target_count` unique ABC remix combinations from an operator-isolated clip pool:
      - Requires `target_count >= 1` (editor must explicitly specify count; 0 -> refuse).
      - Splits clips evenly into A / B / C (remainder -> A then B).
      - Draws 1 clip from A, 1 from B, 1 from C, allowing shuffled order (ABC/ACB/BAC/BCA/CAB/CBA).
      - Hard 3-minute ceiling: if a combo exceeds `max_total_duration_sec` (default 180s),
        DISCARDS it and re-draws until `target_count` valid combos are filled!
    """
    if not target_count or target_count < 1:
        raise ValueError("必须由剪辑手动填写目标混剪条数（≥ 1），不填不混拼")
    if len(clips) < 3:
        raise ValueError(f"当前运营素材池仅有 {len(clips)} 条短片，至少需要 3 条才能分 ABC 三组混剪")

    rng = random.Random(seed)
    buckets = split_clips_into_abc_buckets(clips, seed=seed)
    a_list, b_list, c_list = buckets["A"], buckets["B"], buckets["C"]
    if not a_list or not b_list or not c_list:
        raise ValueError("ABC 三组均需至少包含 1 条素材")

    group_orders = list(permutations(["A", "B", "C"])) if allow_shuffle_order else [("A", "B", "C")]

    # Build candidate space without materializing millions of combos: random rejection sampling
    # with deterministic fallback when small pool is nearly exhausted.
    selected: list[dict[str, Any]] = []
    seen_sequences: set[tuple[int, int, int]] = set()
    discarded_over_3min = 0

    max_attempts = max(target_count * 40, 400)
    for _ in range(max_attempts):
        if len(selected) >= target_count:
            break
        ca = rng.choice(a_list)
        cb = rng.choice(b_list)
        cc = rng.choice(c_list)
        order = rng.choice(group_orders)
        by_group = {"A": ca, "B": cb, "C": cc}
        ordered_clips = [by_group[g] for g in order]
        seq_key = (int(ordered_clips[0]["id"]), int(ordered_clips[1]["id"]), int(ordered_clips[2]["id"]))
        if seq_key in seen_sequences:
            continue

        total_dur = round(sum(float(x.get("duration_sec") or 15.0) for x in ordered_clips), 2)
        if total_dur > max_total_duration_sec:
            discarded_over_3min += 1
            continue

        seen_sequences.add(seq_key)
        selected.append(
            {
                "index": len(selected) + 1,
                "group_order": "".join(order),
                "asset_ids": [int(x["id"]) for x in ordered_clips],
                "clip_titles": [str(x.get("title") or f"#{x['id']}") for x in ordered_clips],
                "total_duration_sec": total_dur,
            }
        )

    # Exact exhaustive fill for small pools if random sampling missed remaining valid triples
    if len(selected) < target_count and len(a_list) * len(b_list) * len(c_list) <= 5000:
        for ca in a_list:
            for cb in b_list:
                for cc in c_list:
                    if len(selected) >= target_count:
                        break
                    total_dur = round(
                        float(ca.get("duration_sec") or 15.0)
                        + float(cb.get("duration_sec") or 15.0)
                        + float(cc.get("duration_sec") or 15.0),
                        2,
                    )
                    if total_dur > max_total_duration_sec:
                        continue
                    for order in group_orders:
                        if len(selected) >= target_count:
                            break
                        by_group = {"A": ca, "B": cb, "C": cc}
                        ordered_clips = [by_group[g] for g in order]
                        seq_key = (
                            int(ordered_clips[0]["id"]),
                            int(ordered_clips[1]["id"]),
                            int(ordered_clips[2]["id"]),
                        )
                        if seq_key in seen_sequences:
                            continue
                        seen_sequences.add(seq_key)
                        selected.append(
                            {
                                "index": len(selected) + 1,
                                "group_order": "".join(order),
                                "asset_ids": [int(x["id"]) for x in ordered_clips],
                                "clip_titles": [str(x.get("title") or f"#{x['id']}") for x in ordered_clips],
                                "total_duration_sec": total_dur,
                            }
                        )

    return {
        "buckets": {
            "A": [{"id": x["id"], "title": x.get("title"), "duration_sec": x.get("duration_sec")} for x in a_list],
            "B": [{"id": x["id"], "title": x.get("title"), "duration_sec": x.get("duration_sec")} for x in b_list],
            "C": [{"id": x["id"], "title": x.get("title"), "duration_sec": x.get("duration_sec")} for x in c_list],
        },
        "bucket_counts": {"A": len(a_list), "B": len(b_list), "C": len(c_list)},
        "requested_count": target_count,
        "generated_count": len(selected),
        "discarded_over_3min": discarded_over_3min,
        "max_total_duration_sec": max_total_duration_sec,
        "combinations": selected,
    }


def _find_cjk_bold_font() -> str | None:
    candidates = [
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\msyh.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    ]
    for p in candidates:
        if Path(p).is_file():
            return p
    return None


def render_top_banner_png(
    output_png: Path,
    badge: str = "正品保障",
    line1: str = "福利活动大促",
    line2: str = "拍一发三 厂家直发",
    width: int = 1080,
    height: int = 230,
) -> Path:
    """
    Render a high-contrast commercial ad top banner (yellow background + left red badge +
    bold red/white outlined 2-line Chinese copy) cleanly via Pillow.
    """
    from PIL import Image, ImageDraw, ImageFont  # type: ignore

    img = Image.new("RGBA", (width, height), (254, 240, 62, 255))
    draw = ImageDraw.Draw(img)

    # Subtle top-to-bottom warm yellow gradient
    for y in range(height):
        ratio = y / max(height - 1, 1)
        g = int(242 - 18 * ratio)
        b = int(58 - 22 * ratio)
        draw.line([(0, y), (width, y)], fill=(254, g, b, 255))

    font_path = _find_cjk_bold_font()

    def _font(size: int):
        if font_path:
            return ImageFont.truetype(font_path, size)
        return ImageFont.load_default()

    # Left red rounded badge box (2 rows of 2 chars if 4 chars like 正品保障)
    pad = 16
    badge_w = 216
    badge_box = [pad, pad, pad + badge_w, height - pad]
    draw.rounded_rectangle(badge_box, radius=22, fill=(220, 38, 38, 255))

    b_text = (badge or "正品保障").strip()
    if len(b_text) == 4:
        b_lines = [b_text[:2], b_text[2:]]
        bf = _font(72)
        for idx, bl in enumerate(b_lines):
            bbox = draw.textbbox((0, 0), bl, font=bf)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            cx = pad + (badge_w - tw) / 2
            cy = pad + 12 + idx * 88
            draw.text((cx, cy), bl, font=bf, fill=(255, 255, 255, 255), stroke_width=4, stroke_fill=(20, 20, 20, 255))
    else:
        bf = _font(54)
        bbox = draw.textbbox((0, 0), b_text[:6], font=bf)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text(
            (pad + (badge_w - tw) / 2, (height - th) / 2 - 6),
            b_text[:6],
            font=bf,
            fill=(255, 255, 255, 255),
            stroke_width=4,
            stroke_fill=(20, 20, 20, 255),
        )

    # Right text zone: Line 1 (big bold white-filled red/blue outlined headline) + Line 2 (bold red/white)
    right_x = pad + badge_w + 20
    right_w = width - right_x - 20

    l1 = (line1 or "").strip()
    f1_size = 76 if len(l1) <= 10 else 64 if len(l1) <= 13 else 52
    f1 = _font(f1_size)
    b1 = draw.textbbox((0, 0), l1, font=f1)
    tw1 = b1[2] - b1[0]
    x1 = right_x + max(0, (right_w - tw1) / 2)
    y1 = 22 if line2.strip() else (height - (b1[3] - b1[1])) / 2 - 6
    # Outer red glow stroke + crisp white fill
    draw.text((x1, y1), l1, font=f1, fill=(255, 255, 255, 255), stroke_width=10, stroke_fill=(217, 45, 32, 255))

    l2 = (line2 or "").strip()
    if l2:
        f2_size = 50 if len(l2) <= 14 else 40
        f2 = _font(f2_size)
        b2 = draw.textbbox((0, 0), l2, font=f2)
        tw2 = b2[2] - b2[0]
        x2 = right_x + max(0, (right_w - tw2) / 2)
        y2 = 134
        draw.text((x2, y2), l2, font=f2, fill=(220, 38, 38, 255), stroke_width=6, stroke_fill=(255, 255, 255, 255))

    output_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(output_png), format="PNG")
    return output_png


def _fmt_ass_time(sec: float) -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - int(sec)) * 100))
    if cs >= 100:
        cs = 99
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def build_yellow_ass_subtitle(
    lines: list[str],
    output_ass: Path,
    total_duration_sec: float,
) -> Path:
    """
    Build 1080x1920 ASS subtitles: bright yellow bold text with thick black outline,
    strictly anchored at MarginV=510 (safe zone ABOVE the bottom fixed product compliance PNG).
    """
    clean_lines = [ln.strip() for ln in lines if ln and ln.strip()]
    if not clean_lines:
        clean_lines = [""]
    per_line = max(1.2, float(total_duration_sec) / len(clean_lines))

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: OralYellow,Microsoft YaHei,62,&H0000F2FF,&H0000FFFF,&H00000000,&H80000000,"
        "-1,0,0,0,100,100,1,0,1,6,2,2,46,46,520,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events: list[str] = []
    for idx, text in enumerate(clean_lines):
        if not text:
            continue
        t0 = idx * per_line
        t1 = min(total_duration_sec, (idx + 1) * per_line)
        safe_txt = text.replace("\n", "\\N").replace("{", "").replace("}", "")
        events.append(f"Dialogue: 0,{_fmt_ass_time(t0)},{_fmt_ass_time(t1)},OralYellow,,0,0,0,,{safe_txt}")

    output_ass.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return output_ass


def process_broll_clip_dedup(
    input_mp4: Path,
    output_mp4: Path,
    reverse: bool = True,
    has_packaging_text: bool = True,
    allow_mirror_if_no_text: bool = False,
    target_duration_sec: float | None = None,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    seed: int | None = None,
) -> dict[str, Any]:
    """
    4-Layer Safe Deduplication for Shared Product B-roll:
      1. NEVER applies horizontal mirror (`hflip`) when `has_packaging_text=True`!
      2. Time dedup: optional FFmpeg `reverse` (default True for smooth product entry) +
         subtle random start trim + subtle speed factor (0.94x-1.08x).
      3. Spatial dedup: gentle 3%-6% aspect-preserving zoom-crop (zero distortion!).
      4. Color & container dedup: subtle brightness/contrast/saturation jitter + `-map_metadata -1`.
    """
    ffmpeg = resolve_media_bin("ffmpeg")
    meta = probe_media_file(input_mp4)
    src_dur = float(meta.get("duration_sec") or 3.0)
    rng = random.Random(seed)

    # Layer 2: subtle random trim & speed
    trim_start = 0.0
    if src_dur > 2.5:
        trim_start = round(rng.uniform(0.0, min(0.45, src_dur * 0.12)), 2)
    speed = round(rng.uniform(0.95, 1.07), 3)

    # Layer 3: subtle 3%-6% aspect-preserving zoom-crop (NO stretch!)
    crop_ratio = round(rng.uniform(0.94, 0.97), 3)
    # Layer 4: subtle color jitter
    br = round(rng.uniform(-0.02, 0.03), 3)
    ct = round(rng.uniform(0.98, 1.05), 3)
    sat = round(rng.uniform(0.96, 1.07), 3)

    v_parts: list[str] = []
    if reverse:
        v_parts.append("reverse")
    if allow_mirror_if_no_text and not has_packaging_text and rng.random() > 0.5:
        v_parts.append("hflip")
    v_parts.append(f"setpts={1.0 / speed:.4f}*PTS")
    v_parts.append(
        f"crop=iw*{crop_ratio}:ih*{crop_ratio}:(iw-ow)/2:(ih-oh)/2,"
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},setsar=1,fps={fps},"
        f"eq=brightness={br}:contrast={ct}:saturation={sat},format=yuv420p"
    )

    cmd = [ffmpeg, "-y"]
    if trim_start > 0.01:
        cmd.extend(["-ss", f"{trim_start:.2f}"])
    cmd.extend(["-i", str(input_mp4)])
    if target_duration_sec and target_duration_sec > 0.5:
        cmd.extend(["-t", f"{target_duration_sec:.2f}"])
    cmd.extend(
        [
            "-an",
            "-vf",
            ",".join(v_parts),
            "-map_metadata",
            "-1",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "22",
            "-movflags",
            "+faststart",
            str(output_mp4),
        ]
    )
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0 or not output_mp4.exists():
        raise RuntimeError(f"空镜倒放去重处理失败：{proc.stderr[-400:]}")
    out_meta = probe_media_file(output_mp4)
    return {
        "reversed": reverse,
        "mirrored": False if has_packaging_text else allow_mirror_if_no_text,
        "speed": speed,
        "crop_ratio": crop_ratio,
        "meta": out_meta,
    }


def _escape_ffmpeg_filter_path(p: Path) -> str:
    # Escape Windows drive colon and backslashes for FFmpeg `ass=` filter
    s = str(p).replace("\\", "/")
    s = s.replace(":", "\\:")
    return s


def compose_1080p_ad_video(
    input_videos: list[Path],
    output_mp4: Path,
    video_style: str = "oral",  # "oral" (adds top banner) | "drama" (no top banner)
    bottom_compliance_png: Path | None = None,
    top_banner_png: Path | None = None,
    top_banner_text: dict[str, str] | None = None,
    subtitle_lines: list[str] | None = None,
    bgm_file: Path | None = None,
    bgm_volume: float = 0.18,
    color_filter: str = "warm_clean",
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
) -> dict[str, Any]:
    """
    Unified 1080p 4-Layer Ad Video Compositor (strictly aspect-ratio-preserving, zero warping):
      Layer 1: Concatenated & aspect-preserved 1080x1920 video (420p/720p -> clean 1080p)
      Layer 2: Top Banner (ONLY when video_style == 'oral'; supports uploaded PNG or Pillow 2-line text)
      Layer 3: Bottom Fixed Product Compliance PNG (mandatory when provided, zero distortion)
      Layer 4: Safe-zone yellow bold black-outline ASS subtitles + categorized BGM mix
    """
    ffmpeg = resolve_media_bin("ffmpeg")
    if not input_videos:
        raise ValueError("至少需要 1 个视频素材进行 1080p 合成")

    work_dir = output_mp4.parent
    # Resolve top banner PNG (only for oral style!)
    effective_top_banner: Path | None = None
    if video_style == "oral":
        if top_banner_png and top_banner_png.is_file():
            effective_top_banner = top_banner_png
        elif top_banner_text and (top_banner_text.get("line1") or "").strip():
            effective_top_banner = render_top_banner_png(
                work_dir / "rendered_top_banner.png",
                badge=top_banner_text.get("badge") or "正品保障",
                line1=top_banner_text.get("line1") or "",
                line2=top_banner_text.get("line2") or "",
                width=width,
            )

    cmd = [ffmpeg, "-y"]
    total_dur = 0.0
    metas: list[dict] = []
    for f in input_videos:
        cmd.extend(["-i", str(f)])
        m = probe_media_file(f)
        metas.append(m)
        total_dur += float(m.get("duration_sec") or 0.0)

    next_idx = len(input_videos)
    top_idx: int | None = None
    if effective_top_banner is not None:
        cmd.extend(["-i", str(effective_top_banner)])
        top_idx = next_idx
        next_idx += 1

    bottom_idx: int | None = None
    if bottom_compliance_png is not None and bottom_compliance_png.is_file():
        cmd.extend(["-i", str(bottom_compliance_png)])
        bottom_idx = next_idx
        next_idx += 1

    bgm_idx: int | None = None
    if bgm_file is not None and bgm_file.is_file():
        cmd.extend(["-stream_loop", "-1", "-i", str(bgm_file)])
        bgm_idx = next_idx
        next_idx += 1

    filter_parts: list[str] = []
    concat_inputs: list[str] = []
    color_expr = FILTER_PRESETS.get(color_filter, "")

    # Layer 1: Aspect-preserving increase+crop -> 1080x1920 (NEVER stretches faces or product boxes!)
    for idx, m in enumerate(metas):
        v_chain = (
            f"[{idx}:v]scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={width}:{height},setsar=1,fps={fps}"
        )
        if color_expr:
            v_chain += f",{color_expr}"
        v_chain += f",format=yuv420p[v{idx}]"
        filter_parts.append(v_chain)

        if m["has_audio"]:
            filter_parts.append(f"[{idx}:a]aformat=sample_rates=44100:channel_layouts=stereo[a{idx}]")
        else:
            dur = max(float(m["duration_sec"] or 0.5), 0.5)
            filter_parts.append(f"anullsrc=r=44100:cl=stereo:d={dur:.2f}[a{idx}]")
        concat_inputs.append(f"[v{idx}][a{idx}]")

    n = len(input_videos)
    if n == 1:
        v_cur = "[v0]"
        a_main = "[a0]"
    else:
        filter_parts.append(f"{''.join(concat_inputs)}concat=n={n}:v=1:a=1[vcat][amain]")
        v_cur = "[vcat]"
        a_main = "[amain]"

    # Layer 2: Oral-only top banner at (0, 0), preserving banner aspect ratio across full 1080 width
    if top_idx is not None:
        filter_parts.append(f"[{top_idx}:v]scale={width}:-1:flags=lanczos[topb]")
        filter_parts.append(f"{v_cur}[topb]overlay=x=0:y=0[vtop]")
        v_cur = "[vtop]"

    # Layer 3: Bottom fixed product compliance PNG (aspect-preserving, pinned at bottom center)
    if bottom_idx is not None:
        filter_parts.append(
            f"[{bottom_idx}:v]scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos[botc]"
        )
        filter_parts.append(f"{v_cur}[botc]overlay=x=(W-w)/2:y=H-h[vbot]")
        v_cur = "[vbot]"

    # Layer 4: Safe-zone yellow bold black-outline ASS subtitles
    if subtitle_lines and any(ln.strip() for ln in subtitle_lines):
        ass_path = build_yellow_ass_subtitle(subtitle_lines, work_dir / "oral_sub.ass", max(total_dur, 1.0))
        esc_ass = _escape_ffmpeg_filter_path(ass_path)
        filter_parts.append(f"{v_cur}ass='{esc_ass}'[vsub]")
        v_cur = "[vsub]"

    # Ensure clean yuv420p output tag
    filter_parts.append(f"{v_cur}format=yuv420p[vout]")

    # Audio mixing with categorized BGM
    if bgm_idx is not None:
        vol = max(0.05, min(0.8, float(bgm_volume)))
        filter_parts.append(
            f"[{bgm_idx}:a]aformat=sample_rates=44100:channel_layouts=stereo,volume={vol:.2f}[abgm]"
        )
        filter_parts.append(f"{a_main}[abgm]amix=inputs=2:duration=first:dropout_transition=2[aout]")
        a_map = "[aout]"
    else:
        a_map = a_main

    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[vout]",
            "-map",
            a_map,
            "-map_metadata",
            "-1",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "21",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(output_mp4),
        ]
    )
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
    if proc.returncode != 0 or not output_mp4.exists():
        raise RuntimeError(f"FFmpeg 1080p 四层合成失败：{proc.stderr[-500:]}")
    return probe_media_file(output_mp4)
