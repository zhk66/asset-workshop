import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
from typing import Any

from app.core.config import get_settings


def _configure_model_cache_env() -> Path:
    """Strictly pin ALL HuggingFace / PyTorch / Whisper / Demucs model caches onto D:\\AGY_Work\\models (never C:)."""
    settings = get_settings()
    root = Path(settings.local_models_dir or r"D:\AGY_Work\models")
    hf_dir = root / "hf"
    torch_dir = root / "torch"
    whisper_dir = root / "whisper"
    for d in (root, hf_dir, torch_dir, whisper_dir):
        d.mkdir(parents=True, exist_ok=True)
    os.environ["HF_HUB_DISABLE_XET"] = "1"
    os.environ["HF_HOME"] = str(hf_dir)
    os.environ["HF_HUB_CACHE"] = str(hf_dir / "hub")
    os.environ["TORCH_HOME"] = str(torch_dir)
    os.environ["XDG_CACHE_HOME"] = str(root / "cache")
    return root


_whisper_lock = threading.Lock()
_whisper_model: Any | None = None
_whisper_device: str = "cpu"

_demucs_lock = threading.Lock()
_demucs_model: Any | None = None
_demucs_device: str = "cpu"


def _fmt_hhmmss(sec: float) -> str:
    total = max(int(round(sec)), 0)
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def _resolve_local_whisper_model_ref(root: Path, model_size: str) -> str | None:
    """Return local Whisper model directory only when `model.bin` is complete (never load partial downloads)."""
    min_bytes = 50 * 1024 * 1024 if model_size in {"tiny", "base"} else 200 * 1024 * 1024
    local_dir = root / f"whisper-{model_size}-local"
    local_bin = local_dir / "model.bin"
    if (local_dir / "config.json").exists() and local_bin.exists() and local_bin.stat().st_size >= min_bytes:
        return str(local_dir)

    whisper_cache = root / "whisper"
    if whisper_cache.exists():
        for bin_file in whisper_cache.rglob("model.bin"):
            if bin_file.stat().st_size >= min_bytes and (bin_file.parent / "config.json").exists():
                return str(bin_file.parent)
    return None


def get_local_gpu_capabilities() -> dict:
    """Inspect local RTX 3060 CUDA, Faster-Whisper, and Demucs readiness without throwing."""
    settings = get_settings()
    root = _configure_model_cache_env()

    ct2_cuda_count = 0
    whisper_installed = False
    try:
        import ctranslate2  # type: ignore
        import faster_whisper  # type: ignore  # noqa: F401

        whisper_installed = True
        ct2_cuda_count = int(ctranslate2.get_cuda_device_count())
    except Exception:
        pass

    whisper_weights_ready = bool(_resolve_local_whisper_model_ref(root, settings.whisper_model_size))

    torch_cuda = False
    gpu_name = None
    demucs_installed = False
    try:
        import torch  # type: ignore

        torch_cuda = bool(torch.cuda.is_available())
        if torch_cuda:
            gpu_name = torch.cuda.get_device_name(0)
        import demucs.pretrained  # type: ignore  # noqa: F401

        demucs_installed = True
    except Exception:
        pass

    return {
        "local_gpu_enabled": settings.local_gpu_enabled,
        "models_dir": settings.local_models_dir,
        "faster_whisper_installed": whisper_installed,
        "whisper_weights_ready": whisper_weights_ready,
        "whisper_model_size": settings.whisper_model_size,
        "ct2_cuda_devices": ct2_cuda_count,
        "demucs_installed": demucs_installed,
        "demucs_model": settings.demucs_model,
        "torch_cuda_available": torch_cuda,
        "gpu_name": gpu_name,
    }


def _get_whisper_model() -> tuple[Any, str]:
    global _whisper_model, _whisper_device
    with _whisper_lock:
        if _whisper_model is not None:
            return _whisper_model, _whisper_device
        root = _configure_model_cache_env()
        settings = get_settings()
        import ctranslate2  # type: ignore
        from faster_whisper import WhisperModel  # type: ignore

        model_ref = _resolve_local_whisper_model_ref(root, settings.whisper_model_size)
        if not model_ref:
            raise RuntimeError(
                "本机尚未完成 Faster-Whisper 权重下载，请先运行 D:\\AGY_Work\\install_rtx3060_models.ps1 完成权重下载（支持断点续传）后重试。"
            )

        cuda_ok = False
        try:
            cuda_ok = int(ctranslate2.get_cuda_device_count()) > 0
        except Exception:
            cuda_ok = False

        download_root = str(root / "whisper")
        # Try CUDA float16 first on RTX 3060; gracefully fall back to CPU int8 if cuDNN DLL is missing
        if cuda_ok:
            try:
                _whisper_model = WhisperModel(
                    model_ref,
                    device="cuda",
                    compute_type="float16",
                    download_root=download_root,
                    local_files_only=True,
                )
                _whisper_device = "cuda"
                return _whisper_model, _whisper_device
            except Exception:
                pass

        _whisper_model = WhisperModel(
            model_ref,
            device="cpu",
            compute_type="int8",
            download_root=download_root,
            local_files_only=True,
        )
        _whisper_device = "cpu"
        return _whisper_model, _whisper_device


def transcribe_video_to_asr_slices(video_path: Path) -> dict:
    """
    Run local Faster-Whisper ASR on a video/audio file to produce TRUE verbatim Chinese speech
    and exact timestamped atomic slices (`asr_001..asr_N`) ready for OTC 12-station breakdown.
    """
    settings = get_settings()
    if not settings.local_gpu_enabled:
        raise RuntimeError("LOCAL_GPU_ENABLED=false，未启用本地 ASR")

    t0 = time.time()
    work_root = Path(r"D:\AGY_Work")
    work_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aw_asr_", dir=str(work_root)) as tmp:
        wav_path = Path(tmp) / "audio_16k.wav"
        proc = subprocess.run(
            [
                settings.ffmpeg_bin,
                "-y",
                "-i",
                str(video_path),
                "-vn",
                "-acodec",
                "pcm_s16le",
                "-ar",
                "16000",
                "-ac",
                "1",
                str(wav_path),
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode != 0 or not wav_path.exists():
            raise RuntimeError(f"FFmpeg 提取 ASR 音轨失败：{proc.stderr[-200:]}")

        model, device = _get_whisper_model()
        try:
            segments_iter, info = model.transcribe(
                str(wav_path),
                language="zh",
                vad_filter=True,
                beam_size=3,
                initial_prompt="以下是普通话短视频带货口播，请使用简体中文并加标点符号。",
            )
            raw_segments = list(segments_iter)
        except Exception:
            # If CUDA runtime DLL (e.g. cublas/cudnn) failed during inference, auto-fallback cleanly to CPU int8!
            global _whisper_model, _whisper_device
            with _whisper_lock:
                root = _configure_model_cache_env()
                from faster_whisper import WhisperModel  # type: ignore

                model_ref = _resolve_local_whisper_model_ref(root, settings.whisper_model_size)
                if not model_ref:
                    raise RuntimeError(
                        "本机尚未完成 Faster-Whisper 权重下载，请先运行 D:\\AGY_Work\\install_rtx3060_models.ps1 完成权重下载（支持断点续传）后重试。"
                    )
                _whisper_model = WhisperModel(
                    model_ref,
                    device="cpu",
                    compute_type="int8",
                    download_root=str(root / "whisper"),
                    local_files_only=True,
                )
                _whisper_device = "cpu"
                model, device = _whisper_model, _whisper_device
            segments_iter, info = model.transcribe(
                str(wav_path),
                language="zh",
                vad_filter=True,
                beam_size=3,
                initial_prompt="以下是普通话短视频带货口播，请使用简体中文并加标点符号。",
            )
            raw_segments = list(segments_iter)

        slices: list[dict] = []
        texts: list[str] = []
        for idx, seg in enumerate(raw_segments, start=1):
            txt = (seg.text or "").strip()
            if not txt:
                continue
            slices.append(
                {
                    "id": f"asr_{idx:03d}",
                    "start_time": _fmt_hhmmss(seg.start),
                    "end_time": _fmt_hhmmss(seg.end),
                    "start_sec": round(float(seg.start), 2),
                    "end_sec": round(float(seg.end), 2),
                    "text": txt,
                }
            )
            texts.append(txt)

        return {
            "provider": f"local:faster-whisper-{settings.whisper_model_size}({device})",
            "device": device,
            "language": getattr(info, "language", "zh"),
            "duration_sec": round(float(getattr(info, "duration", 0.0) or 0.0), 1),
            "elapsed_sec": round(time.time() - t0, 2),
            "full_text": "".join(texts),
            "slices": slices,
        }


def _get_demucs_model() -> tuple[Any, str]:
    global _demucs_model, _demucs_device
    with _demucs_lock:
        if _demucs_model is not None:
            return _demucs_model, _demucs_device
        _configure_model_cache_env()
        settings = get_settings()
        try:
            import torch  # type: ignore
            from demucs.pretrained import get_model  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "本机尚未安装 PyTorch CUDA / Demucs 依赖，请先运行 D:\\AGY_Work\\install_rtx3060_models.ps1 安装完成后重试。"
            ) from exc

        device = "cuda" if torch.cuda.is_available() else "cpu"
        model = get_model(settings.demucs_model)
        model.to(device)
        model.eval()
        _demucs_model = model
        _demucs_device = device
        return _demucs_model, _demucs_device


def separate_vocals_and_bgm(input_media_path: Path, output_dir: Path) -> dict:
    """
    Run Meta's open-source Demucs (`htdemucs`) locally on RTX 3060 (or CPU fallback) to separate
    any video/audio track into TWO truly clean stems:
      1. `vocals.mp3`: 纯人声口播（去除了背景音乐）
      2. `no_vocals.mp3`: 纯 BGM 伴奏（完全去除了口播人声）
    Uses soundfile + FFmpeg for 100% reliable Windows I/O (zero torchaudio backend quirks).
    """
    settings = get_settings()
    if not settings.local_gpu_enabled:
        raise RuntimeError("LOCAL_GPU_ENABLED=false，未启用本地 Demucs 音轨分离")

    t0 = time.time()
    output_dir.mkdir(parents=True, exist_ok=True)
    model, device = _get_demucs_model()
    sr = int(model.samplerate)

    try:
        import numpy as np  # type: ignore
        import soundfile as sf  # type: ignore
        import torch  # type: ignore
        from demucs.apply import apply_model  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "本机尚未安装 PyTorch CUDA / Demucs 依赖，请先运行 D:\\AGY_Work\\install_rtx3060_models.ps1 安装完成后重试。"
        ) from exc

    # Decode input audio to 44.1kHz stereo WAV via FFmpeg
    src_wav = output_dir / "demucs_in.wav"
    proc = subprocess.run(
        [
            settings.ffmpeg_bin,
            "-y",
            "-i",
            str(input_media_path),
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            str(sr),
            "-ac",
            "2",
            str(src_wav),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0 or not src_wav.exists():
        raise RuntimeError(f"FFmpeg 解码音轨失败：{proc.stderr[-200:]}")

    audio_np, _ = sf.read(str(src_wav), dtype="float32", always_2d=True)
    # Shape: (channels, samples) -> (1, channels, samples)
    wav_tensor = torch.from_numpy(audio_np.T).unsqueeze(0).to(device)

    with torch.no_grad():
        sources = apply_model(model, wav_tensor, shifts=1, split=True, overlap=0.25, progress=False)

    # htdemucs sources order: ['drums', 'bass', 'other', 'vocals']
    source_names = list(model.sources)
    vocals_idx = source_names.index("vocals")
    vocals_np = sources[0, vocals_idx].detach().cpu().numpy().T  # (samples, channels)
    bgm_tensor = sum(sources[0, i] for i in range(len(source_names)) if i != vocals_idx)
    bgm_np = bgm_tensor.detach().cpu().numpy().T

    # Clip safely to [-1, 1] and save intermediate WAVs then encode clean MP3s
    vocals_wav = output_dir / "vocals.wav"
    bgm_wav = output_dir / "no_vocals.wav"
    sf.write(str(vocals_wav), np.clip(vocals_np, -1.0, 1.0), sr)
    sf.write(str(bgm_wav), np.clip(bgm_np, -1.0, 1.0), sr)

    vocals_mp3 = output_dir / "vocals.mp3"
    bgm_mp3 = output_dir / "no_vocals.mp3"
    for wav_p, mp3_p in ((vocals_wav, vocals_mp3), (bgm_wav, bgm_mp3)):
        enc = subprocess.run(
            [
                settings.ffmpeg_bin,
                "-y",
                "-i",
                str(wav_p),
                "-acodec",
                "libmp3lame",
                "-q:a",
                "3",
                str(mp3_p),
            ],
            capture_output=True,
            text=True,
            timeout=45,
        )
        if enc.returncode != 0 or not mp3_p.exists():
            raise RuntimeError(f"FFmpeg 编码分离音轨失败：{enc.stderr[-200:]}")

    return {
        "provider": f"local:demucs-{settings.demucs_model}({device})",
        "device": device,
        "elapsed_sec": round(time.time() - t0, 2),
        "vocals_mp3": vocals_mp3,
        "bgm_mp3": bgm_mp3,
    }
