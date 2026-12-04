import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.storage import storage
from app.models.asset import Asset, AssetType, BgmTrack
from app.models.auth import User

FILTER_PRESETS = {
    "none": "",
    "warm_clean": "eq=brightness=0.03:contrast=1.04:saturation=1.06",
    "cool_sharp": "eq=brightness=0.01:contrast=1.06:saturation=0.96,unsharp=3:3:0.4",
    "vivid_ad": "eq=brightness=0.02:contrast=1.08:saturation=1.14",
}


def resolve_media_bin(name: str) -> str:
    settings = get_settings()
    configured = settings.ffmpeg_bin if name == "ffmpeg" else settings.ffprobe_bin
    if shutil.which(configured):
        return configured
    # Auto-detect portable install under D:\workspace\tools\ffmpeg
    win_candidate = Path(r"D:\workspace\tools\ffmpeg") / f"{name}.exe"
    if win_candidate.is_file():
        return str(win_candidate)
    if shutil.which(name):
        return name
    raise RuntimeError(f"未找到 {name} 可执行文件，请检查 PATH 或 D:\\workspace\\tools\\ffmpeg")


def _get_work_tmp_dir() -> Path:
    # Honor user workspace isolation rule: all temp media files go under D:\AGY_Work on Windows
    win_root = Path(r"D:\AGY_Work\tmp_media")
    if Path("D:\\").exists():
        win_root.mkdir(parents=True, exist_ok=True)
        return win_root
    fallback = Path(tempfile.gettempdir()) / "asset_workshop_media"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def compute_file_md5(file_path: Path) -> str:
    h = hashlib.md5()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def probe_media_file(file_path: Path) -> dict:
    ffprobe = resolve_media_bin("ffprobe")
    cmd = [
        ffprobe,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(file_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    info = json.loads(res.stdout)
    streams = info.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    duration = float(info.get("format", {}).get("duration") or 0.0)
    return {
        "duration_sec": round(duration, 2),
        "width": int(v_stream["width"]) if v_stream and v_stream.get("width") else None,
        "height": int(v_stream["height"]) if v_stream and v_stream.get("height") else None,
        "video_codec": v_stream.get("codec_name") if v_stream else None,
        "pix_fmt": v_stream.get("pix_fmt") if v_stream else None,
        "audio_codec": a_stream.get("codec_name") if a_stream else None,
        "has_audio": a_stream is not None,
    }


def _parse_ts_token(token: str) -> float:
    t = token.strip()
    if ":" in t:
        parts = [float(p) for p in t.split(":")]
        if len(parts) == 2:
            return parts[0] * 60.0 + parts[1]
        if len(parts) == 3:
            return parts[0] * 3600.0 + parts[1] * 60.0 + parts[2]
    return float(t)


def parse_violation_ranges(ranges_str: str | None) -> list[tuple[float, float]]:
    """Parse violation time ranges like '00:00-00:03; 00:30-00:32' or '0-3,30-32' into merged sorted intervals."""
    if not ranges_str or not ranges_str.strip():
        return []
    raw_intervals: list[tuple[float, float]] = []
    for part in re.split(r"[;；,，\n]+", ranges_str.strip()):
        part = part.strip()
        if not part or "-" not in part:
            continue
        a, b = part.split("-", 1)
        try:
            s, e = _parse_ts_token(a), _parse_ts_token(b)
            if e > s >= 0:
                raw_intervals.append((s, e))
        except ValueError:
            continue
    if not raw_intervals:
        return []
    raw_intervals.sort()
    merged: list[tuple[float, float]] = [raw_intervals[0]]
    for s, e in raw_intervals[1:]:
        ps, pe = merged[-1]
        if s <= pe + 0.1:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return merged


def verify_video_healthy(file_path: Path) -> dict:
    """Mandatory health gate ensuring repaired video is playable, H.264/yuv420p, with valid audio stream."""
    meta = probe_media_file(file_path)
    issues: list[str] = []
    if meta["duration_sec"] < 0.5:
        issues.append("视频时长异常(<0.5s)")
    if not meta["width"] or not meta["height"]:
        issues.append("缺失有效视频画面流")
    if meta["video_codec"] != "h264":
        issues.append(f"视频编码非标准 H.264 ({meta['video_codec']})")
    if meta["pix_fmt"] != "yuv420p":
        issues.append(f"像素格式非兼容性最佳的 yuv420p ({meta['pix_fmt']})")
    if not meta["has_audio"]:
        issues.append("缺失音频流")
    if file_path.stat().st_size < 1024:
        issues.append("输出文件过小")
    return {"healthy": len(issues) == 0, "issues": issues, "meta": meta}


def run_repair_rejected_video_local(
    input_mp4: Path,
    output_mp4: Path,
    violation_ranges_str: str | None = None,
    color_filter: str = "warm_clean",
    subtle_dedup_crop: bool = True,
    normalize_audio: bool = True,
) -> dict:
    """
    One-click repair for rejected ad videos:
    1. Optionally excises exact violation second intervals (e.g. '00:00-00:03; 00:30-00:32').
    2. Standardizes to H.264 / yuv420p / 30fps CFR / AAC 44.1kHz stereo + faststart + genpts (fixes A/V desync & processing error).
    3. Strips old metadata (-map_metadata -1), applies subtle 2% dedup zoom/filter & audio normalization (new MD5).
    4. Runs mandatory `verify_video_healthy` gate before returning.
    """
    ffmpeg = resolve_media_bin("ffmpeg")
    before_meta = probe_media_file(input_mp4)
    before_md5 = compute_file_md5(input_mp4)
    total_dur = float(before_meta["duration_sec"])

    # Compute kept intervals after removing violation seconds
    cut_intervals = parse_violation_ranges(violation_ranges_str)
    keep_intervals: list[tuple[float, float]] = []
    if cut_intervals and total_dur > 0:
        cursor = 0.0
        for cs, ce in cut_intervals:
            if cs > cursor + 0.15:
                keep_intervals.append((cursor, min(cs, total_dur)))
            cursor = max(cursor, min(ce, total_dur))
        if cursor < total_dur - 0.15:
            keep_intervals.append((cursor, total_dur))
    if not keep_intervals:
        keep_intervals = [(0.0, total_dur)]

    # Build video & audio standardization chain
    v_filters: list[str] = ["fps=30"]
    if subtle_dedup_crop:
        # Subtle 2% zoom-crop changes pixel hash without visible quality loss
        v_filters.append("crop=iw*0.98:ih*0.98,scale=trunc(iw/2)*2:trunc(ih/2)*2")
    else:
        v_filters.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
    color_expr = FILTER_PRESETS.get(color_filter, "")
    if color_expr:
        v_filters.append(color_expr)
    v_filters.append("format=yuv420p")
    v_tail = ",".join(v_filters)

    a_tail = "aformat=sample_rates=44100:channel_layouts=stereo"
    if normalize_audio:
        a_tail += ",loudnorm=I=-16:TP=-1.5:LRA=11"

    filter_parts: list[str] = []
    if len(keep_intervals) == 1 and keep_intervals[0][0] <= 0.05 and keep_intervals[0][1] >= total_dur - 0.1:
        filter_parts.append(f"[0:v]{v_tail}[vout]")
        if before_meta["has_audio"]:
            filter_parts.append(f"[0:a]{a_tail}[aout]")
        else:
            filter_parts.append(f"anullsrc=r=44100:cl=stereo:d={max(total_dur, 0.5):.2f}[aout]")
    else:
        concat_inputs: list[str] = []
        for idx, (ks, ke) in enumerate(keep_intervals):
            filter_parts.append(f"[0:v]trim=start={ks:.2f}:end={ke:.2f},setpts=PTS-STARTPTS[vt{idx}]")
            if before_meta["has_audio"]:
                filter_parts.append(f"[0:a]atrim=start={ks:.2f}:end={ke:.2f},asetpts=PTS-STARTPTS[at{idx}]")
            else:
                filter_parts.append(f"anullsrc=r=44100:cl=stereo:d={max(ke - ks, 0.2):.2f}[at{idx}]")
            concat_inputs.append(f"[vt{idx}][at{idx}]")
        filter_parts.append(f"{''.join(concat_inputs)}concat=n={len(keep_intervals)}:v=1:a=1[vc][ac]")
        filter_parts.append(f"[vc]{v_tail}[vout]")
        filter_parts.append(f"[ac]{a_tail}[aout]")

    cmd = [
        ffmpeg,
        "-y",
        "-fflags",
        "+genpts",
        "-i",
        str(input_mp4),
        "-filter_complex",
        ";".join(filter_parts),
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        "-map_metadata",
        "-1",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "22",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
        str(output_mp4),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg 拒审视频修复失败: {proc.stderr[-500:]}")

    health = verify_video_healthy(output_mp4)
    if not health["healthy"]:
        raise RuntimeError(f"修复后视频未通过正常性体检：{'; '.join(health['issues'])}")

    after_md5 = compute_file_md5(output_mp4)
    return {
        "before_meta": before_meta,
        "after_meta": health["meta"],
        "before_md5": before_md5,
        "after_md5": after_md5,
        "md5_changed": before_md5 != after_md5,
        "excised_ranges": cut_intervals,
        "healthy": True,
    }


def run_extract_bgm_local(input_mp4: Path, output_mp3: Path) -> dict:
    ffmpeg = resolve_media_bin("ffmpeg")
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(input_mp4),
        "-vn",
        "-c:a",
        "libmp3lame",
        "-q:a",
        "3",
        str(output_mp3),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg 音频提取失败: {proc.stderr[-400:]}")
    return probe_media_file(output_mp3)


def run_clip_segment_local(
    input_mp4: Path,
    output_mp4: Path,
    start_sec: float,
    end_sec: float,
) -> dict:
    ffmpeg = resolve_media_bin("ffmpeg")
    duration = max(0.5, end_sec - start_sec)
    cmd = [
        ffmpeg,
        "-y",
        "-ss",
        f"{start_sec:.2f}",
        "-i",
        str(input_mp4),
        "-t",
        f"{duration:.2f}",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
        str(output_mp4),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg 片段截取失败: {proc.stderr[-400:]}")
    return probe_media_file(output_mp4)


def run_concat_videos_local(
    input_files: list[Path],
    output_mp4: Path,
    bgm_file: Path | None = None,
    color_filter: str = "warm_clean",
    width: int = 720,
    height: int = 1280,
    fps: int = 30,
) -> dict:
    """
    Normalize heterogeneous MP4 clips (different codecs/resolutions/fps) to uniform H.264/AAC,
    apply optional light anti-dedup color filter, concatenate seamlessly, and optionally mix BGM.
    """
    ffmpeg = resolve_media_bin("ffmpeg")
    if len(input_files) < 1:
        raise ValueError("至少需要 1 个视频片段进行转码拼接")

    cmd = [ffmpeg, "-y"]
    for f in input_files:
        cmd.extend(["-i", str(f)])
    if bgm_file is not None:
        cmd.extend(["-stream_loop", "-1", "-i", str(bgm_file)])

    filter_parts: list[str] = []
    concat_inputs: list[str] = []
    color_expr = FILTER_PRESETS.get(color_filter, "")

    for idx, f in enumerate(input_files):
        meta = probe_media_file(f)
        v_chain = (
            f"[{idx}:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps},format=yuv420p"
        )
        if color_expr:
            v_chain += f",{color_expr}"
        v_chain += f"[v{idx}]"
        filter_parts.append(v_chain)

        if meta["has_audio"]:
            filter_parts.append(f"[{idx}:a]aformat=sample_rates=44100:channel_layouts=stereo[a{idx}]")
        else:
            dur = max(meta["duration_sec"], 0.5)
            filter_parts.append(f"anullsrc=r=44100:cl=stereo:d={dur:.2f}[a{idx}]")
        concat_inputs.append(f"[v{idx}][a{idx}]")

    n = len(input_files)
    filter_parts.append(f"{''.join(concat_inputs)}concat=n={n}:v=1:a=1[vout][amain]")

    if bgm_file is not None:
        bgm_idx = n
        filter_parts.append(
            f"[{bgm_idx}:a]aformat=sample_rates=44100:channel_layouts=stereo,volume=0.18[abgm]"
        )
        filter_parts.append(
            "[amain][abgm]amix=inputs=2:duration=first:dropout_transition=2[aout]"
        )
        audio_map = "[aout]"
    else:
        audio_map = "[amain]"

    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[vout]",
            "-map",
            audio_map,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(output_mp4),
        ]
    )

    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg 多视频转码拼接失败: {proc.stderr[-500:]}")
    return probe_media_file(output_mp4)


async def extract_bgm_from_asset(
    db: AsyncSession,
    user: User,
    source_asset: Asset,
    title: str,
    video_type: str,
    mood: str | None = None,
) -> BgmTrack:
    work_dir = _get_work_tmp_dir() / f"bgm_{uuid.uuid4().hex[:8]}"
    work_dir.mkdir(parents=True, exist_ok=True)
    try:
        src_path = work_dir / "source.mp4"
        out_path = work_dir / "audio.mp3"
        storage.download_to_file(source_asset.object_key, str(src_path))
        meta = run_extract_bgm_local(src_path, out_path)

        bgm_key = f"team_{user.team_id}/bgm/{uuid.uuid4().hex}.mp3"
        storage.upload_file(str(out_path), bgm_key, content_type="audio/mpeg")

        track = BgmTrack(
            team_id=user.team_id,
            title=title,
            object_key=bgm_key,
            video_type=video_type,
            mood=mood,
            duration_sec=meta["duration_sec"],
            rights_verified=True,
        )
        db.add(track)
        await db.commit()
        await db.refresh(track)
        return track
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


async def clip_segment_from_asset(
    db: AsyncSession,
    user: User,
    source_asset: Asset,
    start_sec: float,
    end_sec: float,
    title: str,
    slot_hint: str | None = None,
    category: str | None = None,
) -> Asset:
    work_dir = _get_work_tmp_dir() / f"clip_{uuid.uuid4().hex[:8]}"
    work_dir.mkdir(parents=True, exist_ok=True)
    try:
        src_path = work_dir / "source.mp4"
        out_path = work_dir / "clip.mp4"
        storage.download_to_file(source_asset.object_key, str(src_path))
        meta = run_clip_segment_local(src_path, out_path, start_sec=start_sec, end_sec=end_sec)
        md5_hex = compute_file_md5(out_path)

        clip_key = f"team_{user.team_id}/raw_clip/{uuid.uuid4().hex}.mp4"
        storage.upload_file(str(out_path), clip_key, content_type="video/mp4")

        clip_asset = Asset(
            team_id=user.team_id,
            title=title,
            asset_type=AssetType.RAW_CLIP.value,
            category=category or source_asset.category,
            slot_hint=slot_hint,
            object_key=clip_key,
            file_md5=md5_hex,
            file_size_bytes=out_path.stat().st_size,
            duration_sec=meta["duration_sec"],
            width=meta["width"],
            height=meta["height"],
            rights_verified=source_asset.rights_verified,
            status="ready",
            tags={"source_asset_id": source_asset.id, "trim": [start_sec, end_sec]},
            created_by=user.id,
        )
        db.add(clip_asset)
        await db.commit()
        await db.refresh(clip_asset)
        return clip_asset
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


async def concat_assets_to_finished(
    db: AsyncSession,
    user: User,
    source_assets: list[Asset],
    title: str,
    bgm_track: BgmTrack | None = None,
    color_filter: str = "warm_clean",
    width: int = 720,
    height: int = 1280,
) -> Asset:
    work_dir = _get_work_tmp_dir() / f"concat_{uuid.uuid4().hex[:8]}"
    work_dir.mkdir(parents=True, exist_ok=True)
    try:
        local_inputs: list[Path] = []
        for idx, asset in enumerate(source_assets):
            p = work_dir / f"in_{idx:02d}.mp4"
            storage.download_to_file(asset.object_key, str(p))
            local_inputs.append(p)

        bgm_local: Path | None = None
        if bgm_track is not None:
            bgm_local = work_dir / "bgm.mp3"
            storage.download_to_file(bgm_track.object_key, str(bgm_local))

        out_path = work_dir / "finished.mp4"
        meta = run_concat_videos_local(
            input_files=local_inputs,
            output_mp4=out_path,
            bgm_file=bgm_local,
            color_filter=color_filter,
            width=width,
            height=height,
        )
        md5_hex = compute_file_md5(out_path)

        out_key = f"team_{user.team_id}/finished/{uuid.uuid4().hex}.mp4"
        storage.upload_file(str(out_path), out_key, content_type="video/mp4")

        finished = Asset(
            team_id=user.team_id,
            title=title,
            asset_type=AssetType.FINISHED.value,
            category=source_assets[0].category if source_assets else None,
            object_key=out_key,
            file_md5=md5_hex,
            file_size_bytes=out_path.stat().st_size,
            duration_sec=meta["duration_sec"],
            width=meta["width"],
            height=meta["height"],
            rights_verified=True,
            status="ready",
            tags={
                "concat_source_ids": [a.id for a in source_assets],
                "bgm_track_id": bgm_track.id if bgm_track else None,
                "color_filter": color_filter,
            },
            created_by=user.id,
        )
        db.add(finished)
        await db.commit()
        await db.refresh(finished)
        return finished
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


async def repair_rejected_video_and_save(
    db: AsyncSession,
    user: User,
    raw_bytes: bytes,
    title: str,
    product_name: str | None = None,
    violation_ranges_str: str | None = None,
    color_filter: str = "warm_clean",
    subtle_dedup_crop: bool = True,
    normalize_audio: bool = True,
) -> tuple[Asset, dict]:
    """Repair uploaded rejected MP4 via FFmpeg, enforce health gate, upload clean MP4 to MinIO & register Asset."""
    work_dir = _get_work_tmp_dir() / f"repair_{uuid.uuid4().hex[:8]}"
    work_dir.mkdir(parents=True, exist_ok=True)
    try:
        src_path = work_dir / "rejected_in.mp4"
        out_path = work_dir / "repaired_out.mp4"
        src_path.write_bytes(raw_bytes)

        report = run_repair_rejected_video_local(
            input_mp4=src_path,
            output_mp4=out_path,
            violation_ranges_str=violation_ranges_str,
            color_filter=color_filter,
            subtle_dedup_crop=subtle_dedup_crop,
            normalize_audio=normalize_audio,
        )

        out_key = f"team_{user.team_id}/finished/repaired_{uuid.uuid4().hex}.mp4"
        storage.upload_file(str(out_path), out_key, content_type="video/mp4")

        after_meta = report["after_meta"]
        repaired_asset = Asset(
            team_id=user.team_id,
            title=title,
            asset_type=AssetType.FINISHED.value,
            product_name=product_name,
            object_key=out_key,
            file_md5=report["after_md5"],
            file_size_bytes=out_path.stat().st_size,
            duration_sec=after_meta["duration_sec"],
            width=after_meta["width"],
            height=after_meta["height"],
            rights_verified=True,
            status="ready",
            tags={
                "repaired_from_rejected": True,
                "before_md5": report["before_md5"],
                "excised_ranges": report["excised_ranges"],
                "color_filter": color_filter,
            },
            created_by=user.id,
        )
        db.add(repaired_asset)
        await db.commit()
        await db.refresh(repaired_asset)
        return repaired_asset, report
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
