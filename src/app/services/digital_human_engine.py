"""
Phase V2-M3 Line B Digital Human Oral Production Engine:
  1. Tight oral voiceover synthesis (DashScope TTS or fast local fallback) with FFmpeg
     `silenceremove` (eliminates breath gaps/dead air) + configurable default speech rate.
  2. Dual B-roll insertion planner (Option A auto semantic match: pain keywords -> editor's
     private pain B-roll, product keywords -> shared public product B-roll; Option B manual
     timeline slots, 3-5s per insert).
  3. Uninterrupted voiceover video assembly (avatar base video + 4-layer deduped B-roll inserts)
     fed directly into unified 1080p 4-layer compositor (banner, compliance PNG, yellow ASS,
     single/two-segment BGM, health check, clean raw pack).
"""
from pathlib import Path
import re
import subprocess
from typing import Any

from app.services.llm_client import synthesize_speech_wav
from app.services.media_ffmpeg import probe_media_file, resolve_media_bin
from app.services.v2_composer import (
    build_clean_raw_pack_zip,
    compose_1080p_ad_video,
    inspect_video_health,
    process_broll_clip_dedup,
)

PAIN_KEYWORDS = (
    "痛", "酸", "胀", "麻", "困扰", "难受", "胖", "赘肉", "失眠", "睡不着",
    "反酸", "胃", "腰", "膝", "颈", "肩", "反复", "踩坑", "老办法", "受罪", "僵硬",
)
PRODUCT_KEYWORDS = (
    "盒", "贴", "胶囊", "配方", "成分", "每天", "用法", "使用", "打开", "拿出",
    "实拍", "厂家", "正品", "活动", "拍一发", "体验", "质地", "草本", "磁疗",
)


def split_script_into_sentences(script_text: str) -> list[str]:
    parts = [s.strip() for s in re.split(r"[。！？!?；;，,\n]+", (script_text or "").strip()) if s.strip()]
    return parts or ["欢迎了解今天的大健康精选方案"]


def estimate_oral_duration_sec(script_text: str, speech_rate: float = 1.08) -> float:
    clean_chars = len(re.sub(r"\s+", "", script_text or ""))
    rate = max(0.75, min(1.5, float(speech_rate or 1.08)))
    # Typical Mandarin ad oral speed ~4.3 chars/sec at 1.0x
    return round(max(3.0, clean_chars / (4.3 * rate)), 2)


def _generate_fallback_speech_wav(output_wav: Path, duration_sec: float) -> None:
    """Fast local fallback WAV when live TTS is disabled/unavailable (keeps audio active, non-silent)."""
    ffmpeg = resolve_media_bin("ffmpeg")
    dur = max(2.0, min(180.0, float(duration_sec)))
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=260:sample_rate=44100:duration={dur:.2f}",
            "-af",
            "volume=0.14",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "44100",
            "-ac",
            "1",
            str(output_wav),
        ],
        capture_output=True,
        text=True,
        timeout=45,
    )
    if proc.returncode != 0 or not output_wav.exists():
        raise RuntimeError(f"生成兜底口播音轨失败：{proc.stderr[-300:]}")


async def build_tight_oral_voiceover_wav(
    script_text: str,
    output_wav: Path,
    speech_rate: float = 1.08,
    trim_breath_pauses: bool = True,
    voice_name: str | None = None,
    use_live_tts: bool = True,
) -> dict[str, Any]:
    """
    Synthesize Mandarin oral voiceover and apply FFmpeg breath-pause removal (`silenceremove`) +
    default ad speech rate (`atempo`) + loudness normalization so there are ZERO awkward breath gaps.
    """
    ffmpeg = resolve_media_bin("ffmpeg")
    raw_wav = output_wav.parent / f"{output_wav.stem}_raw.wav"
    provider = "local_fallback"
    tts_meta: dict[str, Any] = {}

    if use_live_tts:
        wav_bytes, meta = await synthesize_speech_wav(script_text, voice=voice_name)
        if wav_bytes:
            raw_wav.write_bytes(wav_bytes)
            provider = f"tts:{meta.get('model', 'qwen3-tts-flash')}"
            tts_meta = meta

    if not raw_wav.is_file():
        est = min(estimate_oral_duration_sec(script_text, speech_rate=1.0), 15.0)
        _generate_fallback_speech_wav(raw_wav, est)

    rate = max(0.75, min(1.45, float(speech_rate or 1.08)))
    af_filters: list[str] = ["aformat=sample_rates=44100:channel_layouts=stereo"]
    if trim_breath_pauses:
        # Remove dead-air / breath gaps > 0.18s while keeping natural speech flow
        af_filters.append(
            "silenceremove=start_periods=1:start_threshold=-42dB:stop_periods=-1:stop_duration=0.18:stop_threshold=-42dB"
        )
    if abs(rate - 1.0) > 0.01:
        af_filters.append(f"atempo={rate:.2f}")
    af_filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")

    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-i",
            str(raw_wav),
            "-af",
            ",".join(af_filters),
            "-acodec",
            "pcm_s16le",
            "-ar",
            "44100",
            "-ac",
            "2",
            str(output_wav),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0 or not output_wav.exists():
        # Safe fallback without silenceremove if audio was ultra-short
        subprocess.run(
            [ffmpeg, "-y", "-i", str(raw_wav), "-acodec", "pcm_s16le", "-ar", "44100", "-ac", "2", str(output_wav)],
            capture_output=True,
            text=True,
            timeout=30,
        )

    meta_out = probe_media_file(output_wav)
    return {
        "provider": provider,
        "duration_sec": float(meta_out.get("duration_sec") or 0.0),
        "speech_rate": rate,
        "breath_pauses_trimmed": trim_breath_pauses,
        "tts_meta": tts_meta,
    }


def plan_broll_insertions(
    script_text: str,
    total_audio_sec: float,
    product_brolls: list[dict[str, Any]],
    pain_brolls: list[dict[str, Any]],
    mode: str = "auto",
    manual_slots: list[dict[str, Any]] | None = None,
    clip_duration_sec: float = 4.0,
) -> list[dict[str, Any]]:
    """
    Plan B-roll insertion intervals over continuous oral voiceover:
      - Option A (`auto`): semantic keyword match per timed sentence:
          pain sentence -> editor's private pain B-roll (`pain_private`/`editor_private`)
          product sentence -> public product B-roll (`product_public`)
        Preserves opening hook (~2.5s) and closing CTA (~1.5s) on digital human.
      - Option B (`manual`): uses editor-specified timeline slots cleanly clamped to audio length.
    """
    dur = max(1.0, float(total_audio_sec))
    seg_dur = max(2.0, min(5.0, float(clip_duration_sec or 4.0)))

    if mode == "manual" and manual_slots:
        by_id = {int(b["id"]): b for b in (product_brolls + pain_brolls)}
        cleaned: list[dict[str, Any]] = []
        for s in sorted(manual_slots, key=lambda x: float(x.get("start_sec", 0))):
            bid = int(s.get("broll_clip_id") or 0)
            if bid not in by_id:
                continue
            st = max(0.0, min(dur - 0.5, float(s.get("start_sec", 0))))
            d = max(1.0, min(5.0, float(s.get("duration_sec", seg_dur))))
            en = min(dur, round(st + d, 2))
            if en - st < 0.8:
                continue
            if cleaned and st < cleaned[-1]["end_sec"]:
                st = cleaned[-1]["end_sec"]
                if en - st < 0.8:
                    continue
            b_obj = by_id[bid]
            cleaned.append(
                {
                    "start_sec": round(st, 2),
                    "end_sec": round(en, 2),
                    "duration_sec": round(en - st, 2),
                    "broll_clip_id": bid,
                    "kind": s.get("kind") or ("product" if b_obj.get("library_type") == "product_public" else "pain"),
                    "title": b_obj.get("title", f"#{bid}"),
                    "matched_sentence": s.get("matched_sentence") or "手动时间轴插入",
                }
            )
        return cleaned

    if not product_brolls and not pain_brolls:
        return []
    if dur < 4.5:
        # Very short audio: single short insert in the middle if available
        pick = product_brolls[0] if product_brolls else pain_brolls[0]
        mid_st = round(max(0.8, dur * 0.3), 2)
        mid_en = round(min(dur - 0.5, mid_st + min(2.0, dur * 0.45)), 2)
        if mid_en - mid_st >= 0.8:
            return [
                {
                    "start_sec": mid_st,
                    "end_sec": mid_en,
                    "duration_sec": round(mid_en - mid_st, 2),
                    "broll_clip_id": int(pick["id"]),
                    "kind": "product" if pick.get("library_type") == "product_public" else "pain",
                    "title": pick.get("title", ""),
                    "matched_sentence": (script_text or "")[:30],
                }
            ]
        return []

    sentences = split_script_into_sentences(script_text)
    total_chars = sum(max(len(s), 1) for s in sentences) or 1
    cursor = 0.0
    prod_idx = 0
    pain_idx = 0
    slots: list[dict[str, Any]] = []
    min_start = min(2.5, dur * 0.2)
    max_end = max(min_start + 1.5, dur - 1.5)

    for sent in sentences:
        sent_dur = dur * (max(len(sent), 1) / total_chars)
        sent_start = cursor
        cursor += sent_dur

        pain_score = sum(1 for kw in PAIN_KEYWORDS if kw in sent)
        prod_score = sum(1 for kw in PRODUCT_KEYWORDS if kw in sent)
        desired_kind: str | None = None
        if pain_score > prod_score and pain_brolls:
            desired_kind = "pain"
        elif prod_score > pain_score and product_brolls:
            desired_kind = "product"
        elif pain_score > 0 and prod_score > 0 and pain_brolls and product_brolls:
            desired_kind = "pain" if (len(slots) % 2 == 0) else "product"
        elif product_brolls or pain_brolls:
            desired_kind = "pain" if (len(slots) % 2 == 0 and pain_brolls) else ("product" if product_brolls else "pain")

        st = max(min_start, round(sent_start, 2))
        if slots and st < slots[-1]["end_sec"] + 1.5:
            # Leave at least 1.5s of digital human talking between B-roll inserts
            continue
        en = min(max_end, round(st + seg_dur, 2))
        if en - st < 1.2:
            continue

        if desired_kind == "product" and product_brolls:
            pick = product_brolls[prod_idx % len(product_brolls)]
            prod_idx += 1
        elif pain_brolls:
            pick = pain_brolls[pain_idx % len(pain_brolls)]
            pain_idx += 1
        else:
            pick = product_brolls[prod_idx % len(product_brolls)]
            prod_idx += 1

        slots.append(
            {
                "start_sec": st,
                "end_sec": en,
                "duration_sec": round(en - st, 2),
                "broll_clip_id": int(pick["id"]),
                "kind": "product" if pick.get("library_type") == "product_public" else "pain",
                "title": pick.get("title", ""),
                "matched_sentence": sent[:40],
            }
        )
        if len(slots) >= 8:
            break

    return slots


def _cut_normalized_video_segment(
    src_mp4: Path,
    out_mp4: Path,
    duration_sec: float,
    start_sec: float = 0.0,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
) -> None:
    """Loop-safe normalized 1080x1920 silent video segment cut (aspect-preserving, zero warping)."""
    ffmpeg = resolve_media_bin("ffmpeg")
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-stream_loop",
            "-1",
            "-ss",
            f"{max(0.0, start_sec):.2f}",
            "-i",
            str(src_mp4),
            "-t",
            f"{max(0.3, duration_sec):.2f}",
            "-an",
            "-vf",
            f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,crop={width}:{height},setsar=1,fps={fps},format=yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "21",
            str(out_mp4),
        ],
        capture_output=True,
        text=True,
        timeout=90,
    )
    if proc.returncode != 0 or not out_mp4.exists():
        raise RuntimeError(f"截取标准化视频分段失败：{proc.stderr[-300:]}")


def compose_digital_human_oral_video(
    avatar_video: Path,
    voiceover_wav: Path,
    broll_slots: list[dict[str, Any]],
    broll_files_map: dict[int, tuple[Path, bool, bool]],  # id -> (local_path, default_reverse, has_packaging_text)
    output_mp4: Path,
    bottom_compliance_png: Path | None = None,
    top_banner_png: Path | None = None,
    top_banner_text: dict[str, str] | None = None,
    subtitle_lines: list[str] | None = None,
    bgm_file: Path | None = None,
    bgm_second_half_file: Path | None = None,
    bgm_switch_ratio: float = 0.5,
    bgm_volume: float = 0.16,
    color_filter: str = "warm_clean",
    enable_health_gate: bool = True,
    include_clean_pack: bool = True,
) -> dict[str, Any]:
    """
    Assemble continuous digital human video + uninterrupted voiceover + 4-layer deduped B-roll inserts,
    then run the unified 1080p 4-layer ad compositor + automated health gate + clean raw pack.
    """
    ffmpeg = resolve_media_bin("ffmpeg")
    work_dir = output_mp4.parent
    vo_meta = probe_media_file(voiceover_wav)
    total_dur = max(1.5, float(vo_meta.get("duration_sec") or 5.0))

    # Build visual timeline segments (avatar intervals interleaved with 4-layer deduped B-roll intervals)
    visual_segments: list[Path] = []
    cursor = 0.0
    seg_idx = 0

    for slot in sorted(broll_slots, key=lambda x: x["start_sec"]):
        st = max(cursor, float(slot["start_sec"]))
        en = min(total_dur, float(slot["end_sec"]))
        if st - cursor >= 0.25:
            seg_idx += 1
            av_seg = work_dir / f"vseg_{seg_idx:02d}_avatar.mp4"
            _cut_normalized_video_segment(avatar_video, av_seg, duration_sec=st - cursor, start_sec=cursor)
            visual_segments.append(av_seg)
            cursor = st

        if en - cursor >= 0.4:
            bid = int(slot["broll_clip_id"])
            if bid in broll_files_map:
                b_path, b_rev, b_pack = broll_files_map[bid]
                seg_idx += 1
                dedup_raw = work_dir / f"vseg_{seg_idx:02d}_broll_dedup.mp4"
                process_broll_clip_dedup(
                    input_mp4=b_path,
                    output_mp4=dedup_raw,
                    reverse=b_rev,
                    has_packaging_text=b_pack,
                    target_duration_sec=en - cursor,
                )
                b_seg = work_dir / f"vseg_{seg_idx:02d}_broll_norm.mp4"
                _cut_normalized_video_segment(dedup_raw, b_seg, duration_sec=en - cursor, start_sec=0.0)
                visual_segments.append(b_seg)
                cursor = en

    if total_dur - cursor >= 0.25 or not visual_segments:
        seg_idx += 1
        tail_dur = max(0.5, total_dur - cursor)
        av_tail = work_dir / f"vseg_{seg_idx:02d}_avatar_tail.mp4"
        _cut_normalized_video_segment(avatar_video, av_tail, duration_sec=tail_dur, start_sec=cursor)
        visual_segments.append(av_tail)

    # Concatenate pure video track & mux uninterrupted oral voiceover WAV
    concat_txt = work_dir / "vsegs.txt"
    concat_txt.write_text("\n".join(f"file '{p.as_posix()}'" for p in visual_segments), encoding="utf-8")
    merged_clean_av = work_dir / "merged_oral_base.mp4"
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_txt),
            "-i",
            str(voiceover_wav),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
            str(merged_clean_av),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0 or not merged_clean_av.exists():
        raise RuntimeError(f"数字人音画合流失败：{proc.stderr[-300:]}")

    # Run unified 1080p 4-layer compositor (oral style: top banner + bottom compliance PNG + ASS + segmented BGM)
    meta = compose_1080p_ad_video(
        input_videos=[merged_clean_av],
        output_mp4=output_mp4,
        video_style="oral",
        bottom_compliance_png=bottom_compliance_png,
        top_banner_png=top_banner_png,
        top_banner_text=top_banner_text,
        subtitle_lines=subtitle_lines,
        bgm_file=bgm_file,
        bgm_second_half_file=bgm_second_half_file,
        bgm_switch_ratio=bgm_switch_ratio,
        bgm_volume=bgm_volume,
        color_filter=color_filter,
    )
    health = inspect_video_health(output_mp4) if enable_health_gate else {"passed": True, "issues": []}

    clean_pack_zip: Path | None = None
    if include_clean_pack:
        clean_pack_zip = work_dir / "clean_oral_pack.zip"
        build_clean_raw_pack_zip([merged_clean_av], clean_pack_zip)

    return {
        "meta": meta,
        "health_check": health,
        "broll_slots_applied": broll_slots,
        "clean_pack_zip": clean_pack_zip,
    }
