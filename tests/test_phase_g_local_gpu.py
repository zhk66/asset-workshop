import os
from pathlib import Path
from unittest.mock import patch
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.core.database import AsyncSessionLocal
from app.core.storage import storage
from app.main import app
from app.models.asset import Asset
from app.services.local_gpu_audio import _configure_model_cache_env, get_local_gpu_capabilities
from app.services.seed import seed_initial_data


@pytest.fixture
async def client():
    async with AsyncSessionLocal() as db:
        await seed_initial_data(db)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def _login(client: AsyncClient, username: str, password: str) -> str:
    res = await client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return res.json()["access_token"]


def test_local_gpu_cache_strictly_isolated_to_d_drive():
    root = _configure_model_cache_env()
    assert str(root).upper().startswith("D:\\AGY_WORK\\MODELS")
    assert os.environ["HF_HOME"].upper().startswith("D:\\AGY_WORK\\MODELS")
    assert os.environ["TORCH_HOME"].upper().startswith("D:\\AGY_WORK\\MODELS")

    caps = get_local_gpu_capabilities()
    assert caps["faster_whisper_installed"] is True
    assert caps["models_dir"].upper().startswith("D:\\AGY_WORK\\MODELS")


async def test_media_gpu_status_asr_and_three_track_separation_endpoints(client: AsyncClient):
    op_token = await _login(client, "operator", "operator123")
    headers = {"Authorization": f"Bearer {op_token}"}

    # 1. GPU status telemetry endpoint
    st = await client.get("/api/v1/media/gpu-status", headers=headers)
    assert st.status_code == 200, st.text
    st_data = st.json()
    assert st_data["faster_whisper_installed"] is True

    # Upload real MP4 for API contract verification
    real_mp4 = Path(r"D:\AGY_Work\inputs\飞书20261204-165838.mp4")
    uid = uuid.uuid4().hex[:8]
    obj_key = f"team_1/external_viral/gpu_test_{uid}.mp4"
    storage.upload_file(str(real_mp4), obj_key, content_type="video/mp4")

    a_res = await client.post(
        "/api/v1/assets",
        headers=headers,
        json={
            "title": "本地GPU三轨与ASR实测片",
            "asset_type": "external_viral",
            "product_name": "草本热敷贴",
            "object_key": obj_key,
        },
    )
    assert a_res.status_code == 201
    asset_id = a_res.json()["id"]

    try:
        # 2. Verify /media/transcribe-asr endpoint contract (mocked inference for deterministic CI speed)
        fake_asr = {
            "provider": "local:faster-whisper-small(cuda)",
            "device": "cuda",
            "language": "zh",
            "duration_sec": 18.0,
            "elapsed_sec": 1.2,
            "full_text": "胃胀气反反复复总不好？点击下方小黄车了解。",
            "slices": [
                {"id": "asr_001", "start_time": "00:00:00", "end_time": "00:00:04", "start_sec": 0.0, "end_sec": 4.0, "text": "胃胀气反反复复总不好？"},
                {"id": "asr_002", "start_time": "00:00:04", "end_time": "00:00:09", "start_sec": 4.0, "end_sec": 9.0, "text": "点击下方小黄车了解。"},
            ],
        }
        with patch("app.api.v1.media.transcribe_video_to_asr_slices", return_value=fake_asr):
            r_asr = await client.post("/api/v1/media/transcribe-asr", headers=headers, json={"asset_id": asset_id})
            assert r_asr.status_code == 200, r_asr.text
            assert len(r_asr.json()["slices"]) == 2
            assert r_asr.json()["device"] == "cuda"

        # 3. Verify /media/separate-tracks endpoint produces pure video + vocals + BGM presigned & download URLs
        def _fake_sep(in_path: Path, out_dir: Path) -> dict:
            out_dir.mkdir(parents=True, exist_ok=True)
            voc = out_dir / "vocals.mp3"
            bgm = out_dir / "no_vocals.mp3"
            voc.write_bytes(b"ID3" + b"\x00" * 512)
            bgm.write_bytes(b"ID3" + b"\x00" * 512)
            return {
                "provider": "local:demucs-htdemucs(cuda)",
                "device": "cuda",
                "elapsed_sec": 2.4,
                "vocals_mp3": voc,
                "bgm_mp3": bgm,
            }

        with patch("app.api.v1.media.separate_vocals_and_bgm", side_effect=_fake_sep):
            r_sep = await client.post("/api/v1/media/separate-tracks", headers=headers, json={"asset_id": asset_id})
            assert r_sep.status_code == 200, r_sep.text
            sep_data = r_sep.json()
            assert sep_data["video_url"] and "attachment" in sep_data["video_download_url"]
            assert sep_data["vocals_url"] and "attachment" in sep_data["vocals_download_url"]
            assert sep_data["bgm_url"] and "attachment" in sep_data["bgm_download_url"]
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(Asset).where(Asset.id == asset_id))
            await db.commit()
