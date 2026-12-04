import hashlib
import json
from pathlib import Path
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
        "has_audio": a_stream is not None,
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
