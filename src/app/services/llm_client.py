import base64
import json
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Any

import httpx

from app.core.config import get_settings


def is_live_llm_enabled() -> bool:
    settings = get_settings()
    return settings.llm_provider.strip().lower() != "mock" and bool(settings.llm_api_key.strip())


def _api_base() -> str:
    settings = get_settings()
    base = (settings.llm_api_base or "https://dashscope.aliyuncs.com/compatible-mode/v1").rstrip("/")
    return base


def _extract_json_block(text: str) -> Any | None:
    if not text:
        return None
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    # Try matching outermost [...] or {...}
    for open_ch, close_ch in (("[", "]"), ("{", "}")):
        start = cleaned.find(open_ch)
        end = cleaned.rfind(close_ch)
        if start != -1 and end > start:
            try:
                return json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError:
                continue
    return None


async def chat_text(
    system_prompt: str,
    user_prompt: str,
    model: str | None = None,
    temperature: float = 0.3,
    max_tokens: int = 2000,
    timeout: float = 45.0,
) -> tuple[str | None, dict]:
    """Unified OpenAI-compatible async text completion (DashScope / Volcengine / Gemini proxy)."""
    if not is_live_llm_enabled():
        return None, {}

    settings = get_settings()
    target_model = model or settings.llm_model or "qwen-plus"
    payload = {
        "model": target_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    headers = {
        "Authorization": f"Bearer {settings.llm_api_key.strip()}",
        "Content-Type": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(f"{_api_base()}/chat/completions", headers=headers, json=payload)
            if resp.status_code != 200:
                return None, {"error": f"HTTP {resp.status_code}", "detail": resp.text[:300]}
            data = resp.json()
            content = (data.get("choices") or [{}])[0].get("message", {}).get("content")
            usage = data.get("usage") or {}
            return (str(content).strip() if content else None), {
                "model": data.get("model") or target_model,
                "prompt_tokens": usage.get("prompt_tokens", 0),
                "completion_tokens": usage.get("completion_tokens", 0),
                "total_tokens": usage.get("total_tokens", 0),
            }
    except Exception as exc:
        return None, {"error": str(exc)}


async def chat_json(
    system_prompt: str,
    user_prompt: str,
    model: str | None = None,
    temperature: float = 0.1,
    max_tokens: int = 2500,
    timeout: float = 45.0,
) -> tuple[Any | None, dict]:
    text, meta = await chat_text(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=timeout,
    )
    if not text:
        return None, meta
    parsed = _extract_json_block(text)
    if parsed is None:
        meta["parse_error"] = "LLM output was not valid JSON"
    return parsed, meta


def extract_video_keyframes_b64(video_bytes: bytes, max_frames: int = 4) -> list[str]:
    """Extract up to `max_frames` lightweight JPEG keyframes from MP4 bytes using local FFmpeg."""
    if not video_bytes or len(video_bytes) < 2048:
        return []
    settings = get_settings()
    work_root = Path(r"D:\AGY_Work")
    work_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aw_vl_", dir=str(work_root)) as tmp:
        in_path = Path(tmp) / "input.mp4"
        in_path.write_bytes(video_bytes)
        out_pattern = str(Path(tmp) / "frame_%02d.jpg")
        cmd = [
            settings.ffmpeg_bin,
            "-y",
            "-i",
            str(in_path),
            "-vf",
            "fps=1/5,scale=320:-2",
            "-frames:v",
            str(max_frames),
            "-q:v",
            "6",
            out_pattern,
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=25)
        if proc.returncode != 0:
            return []
        frames = sorted(Path(tmp).glob("frame_*.jpg"))[:max_frames]
        return [base64.b64encode(f.read_bytes()).decode("ascii") for f in frames]


async def chat_vision_json(
    system_prompt: str,
    user_prompt: str,
    image_b64_list: list[str],
    model: str | None = None,
    timeout: float = 60.0,
) -> tuple[Any | None, dict]:
    """Call multimodal vision model (`qwen3-vl-plus`) with extracted video keyframes."""
    if not is_live_llm_enabled():
        return None, {}
    settings = get_settings()
    target_model = model or settings.vision_model or "qwen3-vl-plus"
    user_content: list[dict] = [{"type": "text", "text": user_prompt}]
    for b64 in image_b64_list[:4]:
        user_content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
            }
        )
    payload = {
        "model": target_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "temperature": 0.2,
        "max_tokens": 2200,
    }
    headers = {
        "Authorization": f"Bearer {settings.llm_api_key.strip()}",
        "Content-Type": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(f"{_api_base()}/chat/completions", headers=headers, json=payload)
            if resp.status_code != 200:
                return None, {"error": f"HTTP {resp.status_code}", "detail": resp.text[:300]}
            data = resp.json()
            content = (data.get("choices") or [{}])[0].get("message", {}).get("content")
            usage = data.get("usage") or {}
            meta = {
                "model": data.get("model") or target_model,
                "prompt_tokens": usage.get("prompt_tokens", 0),
                "completion_tokens": usage.get("completion_tokens", 0),
                "total_tokens": usage.get("total_tokens", 0),
            }
            if not content:
                return None, meta
            return _extract_json_block(str(content)), meta
    except Exception as exc:
        return None, {"error": str(exc)}


def _split_tts_chunks(text: str, max_chars: int = 400) -> list[str]:
    """Clean bracket tags & split Chinese oral script on sentence boundaries for TTS chunking."""
    cleaned = re.sub(r"\[[^\]]{1,30}\]", "", text or "")
    cleaned = re.sub(r"【[^】]{1,30}】", "", cleaned)
    cleaned = re.sub(r"[#*_`>]+", "", cleaned).strip()
    if not cleaned:
        return []
    sentences = [s.strip() for s in re.split(r"(?<=[。！？?!\n])", cleaned) if s.strip()]
    chunks: list[str] = []
    buf = ""
    for sent in sentences:
        if len(buf) + len(sent) <= max_chars:
            buf += sent
        else:
            if buf:
                chunks.append(buf)
            if len(sent) > max_chars:
                for i in range(0, len(sent), max_chars):
                    chunks.append(sent[i : i + max_chars])
                buf = ""
            else:
                buf = sent
    if buf:
        chunks.append(buf)
    return chunks


async def synthesize_speech_wav(
    text: str,
    voice: str | None = None,
    timeout: float = 45.0,
) -> tuple[bytes | None, dict]:
    """
    Generate real playable WAV voiceover via Alibaba DashScope `qwen3-tts-flash`.
    Automatically chunks long 100s-180s oral scripts and concatenates seamlessly with local FFmpeg.
    """
    settings = get_settings()
    if settings.tts_provider.strip().lower() == "mock" or not settings.llm_api_key.strip():
        return None, {}

    chunks = _split_tts_chunks(text, max_chars=400)
    if not chunks:
        return None, {"error": "empty_text"}

    target_model = settings.tts_model or "qwen3-tts-flash"
    target_voice = voice or settings.tts_voice or "Cherry"
    endpoint = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
    headers = {
        "Authorization": f"Bearer {settings.llm_api_key.strip()}",
        "Content-Type": "application/json",
    }

    wav_parts: list[bytes] = []
    total_chars = 0
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            for chunk in chunks[:6]:
                resp = await client.post(
                    endpoint,
                    headers=headers,
                    json={
                        "model": target_model,
                        "input": {
                            "text": chunk,
                            "voice": target_voice,
                            "language_type": "Chinese",
                        },
                    },
                )
                if resp.status_code != 200:
                    return None, {"error": f"HTTP {resp.status_code}", "detail": resp.text[:300]}
                data = resp.json()
                audio_url = (data.get("output") or {}).get("audio", {}).get("url")
                if not audio_url:
                    return None, {"error": "missing_audio_url"}
                dl = await client.get(audio_url)
                if dl.status_code != 200 or not dl.content:
                    return None, {"error": f"download_failed_{dl.status_code}"}
                wav_parts.append(dl.content)
                total_chars += len(chunk)

        if len(wav_parts) == 1:
            return wav_parts[0], {
                "model": target_model,
                "voice": target_voice,
                "chunks": 1,
                "characters": total_chars,
            }

        # Concatenate multiple WAV chunks seamlessly with local FFmpeg in D:\AGY_Work
        work_root = Path(r"D:\AGY_Work")
        work_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="aw_tts_", dir=str(work_root)) as tmp:
            tmp_dir = Path(tmp)
            list_lines = []
            for idx, part in enumerate(wav_parts):
                p = tmp_dir / f"part_{idx:02d}.wav"
                p.write_bytes(part)
                list_lines.append(f"file '{p.as_posix()}'")
            list_file = tmp_dir / "concat.txt"
            list_file.write_text("\n".join(list_lines), encoding="utf-8")
            out_wav = tmp_dir / "merged.wav"
            proc = subprocess.run(
                [
                    settings.ffmpeg_bin,
                    "-y",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(list_file),
                    "-acodec",
                    "pcm_s16le",
                    "-ar",
                    "24000",
                    "-ac",
                    "1",
                    str(out_wav),
                ],
                capture_output=True,
                timeout=30,
            )
            if proc.returncode != 0 or not out_wav.exists():
                return wav_parts[0], {
                    "model": target_model,
                    "voice": target_voice,
                    "chunks": 1,
                    "characters": len(chunks[0]),
                    "warning": "ffmpeg_concat_fallback",
                }
            return out_wav.read_bytes(), {
                "model": target_model,
                "voice": target_voice,
                "chunks": len(wav_parts),
                "characters": total_chars,
            }
    except Exception as exc:
        return None, {"error": str(exc)}


async def generate_keyframe_image_png(
    prompt: str,
    size: str = "720*1280",
    timeout: float = 60.0,
) -> tuple[bytes | None, dict]:
    """Generate a real 9:16 keyframe PNG via Alibaba DashScope `z-image-turbo` (or configured `image_model`)."""
    if not is_live_llm_enabled():
        return None, {}

    settings = get_settings()
    target_model = settings.image_model or "z-image-turbo"
    endpoint = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
    headers = {
        "Authorization": f"Bearer {settings.llm_api_key.strip()}",
        "Content-Type": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                endpoint,
                headers=headers,
                json={
                    "model": target_model,
                    "input": {
                        "messages": [
                            {"role": "user", "content": [{"text": prompt[:600]}]}
                        ]
                    },
                    "parameters": {"size": size},
                },
            )
            if resp.status_code != 200:
                return None, {"error": f"HTTP {resp.status_code}", "detail": resp.text[:300]}
            data = resp.json()
            contents = (
                ((data.get("output") or {}).get("choices") or [{}])[0]
                .get("message", {})
                .get("content")
                or []
            )
            img_url = next((c.get("image") for c in contents if isinstance(c, dict) and c.get("image")), None)
            if not img_url:
                return None, {"error": "missing_image_url"}
            dl = await client.get(img_url)
            if dl.status_code != 200 or not dl.content:
                return None, {"error": f"download_failed_{dl.status_code}"}
            return dl.content, {"model": target_model, "size": size}
    except Exception as exc:
        return None, {"error": str(exc)}
