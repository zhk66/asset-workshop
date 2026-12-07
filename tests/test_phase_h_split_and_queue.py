import asyncio
from pathlib import Path
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.core.database import AsyncSessionLocal
from app.core.storage import storage
from app.main import app
from app.models.asset import Asset
from app.models.production import RenderBatch, RenderJob
from app.services.media_ffmpeg import compute_split_intervals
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


def test_compute_split_intervals_15s_default_and_scene_snap():
    # 46s with 15s default -> merges 1s trailing stub cleanly into 3rd clip
    segs = compute_split_intervals(46.0, segment_sec=15.0, mode="fixed")
    assert segs == [(0.0, 15.0), (15.0, 30.0), (30.0, 46.0)]

    # Scene snap prefers cut close to 15s (e.g. 14.2s) within [9s, 21s]
    scene_segs = compute_split_intervals(35.0, segment_sec=15.0, mode="scene", scene_cuts=[4.0, 14.2, 29.5])
    assert scene_segs[0] == (0.0, 14.2)
    assert scene_segs[-1][1] == 35.0


async def test_phase7a_auto_split_quick_av_and_compose_remix(client: AsyncClient):
    ed_token = await _login(client, "editor1", "editor123")
    headers = {"Authorization": f"Bearer {ed_token}"}

    real_mp4 = Path(r"D:\AGY_Work\inputs\飞书20261204-165838.mp4")
    uid = uuid.uuid4().hex[:8]
    obj_key = f"team_1/external_viral/long_split_{uid}.mp4"
    storage.upload_file(str(real_mp4), obj_key, content_type="video/mp4")

    a_res = await client.post(
        "/api/v1/assets",
        headers=headers,
        json={
            "title": f"待拆混剪长片_{uid}",
            "asset_type": "external_viral",
            "product_name": "草本护膝贴",
            "object_key": obj_key,
        },
    )
    assert a_res.status_code == 201, a_res.text
    source_id = a_res.json()["id"]
    created_ids = [source_id]

    try:
        # 1. Auto-split real ~18s video into 6s segments (verifies real FFmpeg slicing + product inheritance)
        sp_res = await client.post(
            "/api/v1/media/auto-split-long-video",
            headers=headers,
            json={"source_asset_id": source_id, "segment_sec": 6.0, "mode": "fixed"},
        )
        assert sp_res.status_code == 201, sp_res.text
        sp_data = sp_res.json()
        assert sp_data["clip_count"] >= 2
        clips = sp_data["clips"]
        for c in clips:
            created_ids.append(c["id"])
            assert c["product_name"] == "草本护膝贴"
            assert c["parent_asset_id"] == source_id
            assert c["duration_sec"] and c["duration_sec"] >= 3.0

        # 2. Reload split clips for source
        list_res = await client.get(f"/api/v1/media/split-clips/{source_id}", headers=headers)
        assert list_res.status_code == 200
        assert len(list_res.json()) == len(clips)

        # 3. Quick picture/audio separation when clicking clip #1 (plus cache check)
        av1 = await client.post("/api/v1/media/quick-separate-av", headers=headers, json={"asset_id": clips[0]["id"]})
        assert av1.status_code == 200, av1.text
        av_data = av1.json()
        assert av_data["video_url"] and "attachment" in av_data["video_download_url"]
        assert av_data["has_audio"] is True and av_data["audio_object_key"]

        av2 = await client.post("/api/v1/media/quick-separate-av", headers=headers, json={"asset_id": clips[0]["id"]})
        assert av2.status_code == 200 and av2.json()["cached"] is True

        # 4. Compose A + B remix with clip #1 muted pure-video + clip #2 original audio + separated BGM
        comp = await client.post(
            "/api/v1/media/clip-remix-compose",
            headers=headers,
            json={
                "title": f"草本护膝贴-7A三轨混剪成片_{uid}",
                "items": [
                    {"asset_id": clips[0]["id"], "slot": "A", "audio_mode": "mute"},
                    {"asset_id": clips[-1]["id"], "slot": "B", "audio_mode": "keep"},
                ],
                "bgm_object_key": av_data["audio_object_key"],
                "bgm_volume": 0.3,
                "color_filter": "warm_clean",
            },
        )
        assert comp.status_code == 201, comp.text
        comp_data = comp.json()
        created_ids.append(comp_data["id"])
        assert comp_data["product_name"] == "草本护膝贴"
        assert comp_data["duration_sec"] and comp_data["duration_sec"] >= 8.0
        assert "attachment" in comp_data["download_url"]
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(Asset).where(Asset.id.in_(created_ids)))
            await db.commit()


async def test_phase7b_async_batch_queue_status_and_nonblocking_retry(client: AsyncClient):
    op_token = await _login(client, "operator", "operator123")
    headers = {"Authorization": f"Bearer {op_token}"}

    # 1. Queue status reflects live Ubuntu Redis connectivity
    qs = await client.get("/api/v1/batches/queue-status", headers=headers)
    assert qs.status_code == 200, qs.text
    qs_data = qs.json()
    assert qs_data["redis_connected"] is True
    assert qs_data["queue_name"] == "aw:batch_queue"

    # 2. Submit async batch (1 normal + 1 simulated failure) -> returns immediately as queued
    created = await client.post(
        "/api/v1/batches",
        headers=headers,
        json={
            "name": "7B 异步队列测试批次",
            "batch_type": "lipsync_multi_scene",
            "async_mode": True,
            "job_specs": [
                {"variant_index": 1, "simulate_fail_once": True},
                {"variant_index": 2, "simulate_fail_once": False},
            ],
        },
    )
    assert created.status_code == 201, created.text
    b_data = created.json()
    batch_id = b_data["id"]
    assert b_data["status"] == "queued"
    assert b_data["queue_backend"] in {"redis_arq", "local_bg"}

    try:
        # Poll until partial_failed (within 8s)
        latest = None
        for _ in range(40):
            await asyncio.sleep(0.2)
            r = await client.get(f"/api/v1/batches/{batch_id}", headers=headers)
            assert r.status_code == 200
            latest = r.json()
            if latest["status"] not in {"queued", "running"}:
                break
        assert latest is not None and latest["status"] == "partial_failed", latest
        assert latest["succeeded_jobs"] == 1 and latest["failed_jobs"] == 1

        # 3. Retry failed asynchronously -> transitions cleanly to completed
        ret = await client.post(f"/api/v1/batches/{batch_id}/retry-failed?async_mode=true", headers=headers)
        assert ret.status_code == 200, ret.text
        assert ret.json()["retried_count"] == 1

        final = None
        for _ in range(40):
            await asyncio.sleep(0.2)
            r = await client.get(f"/api/v1/batches/{batch_id}", headers=headers)
            final = r.json()
            if final["status"] not in {"queued", "running"}:
                break
        assert final is not None and final["status"] == "completed", final
        assert final["succeeded_jobs"] == 2 and final["failed_jobs"] == 0
    finally:
        async with AsyncSessionLocal() as db:
            jobs_res = await db.execute(RenderJob.__table__.select().where(RenderJob.batch_id == batch_id))
            out_ids = [row.output_asset_id for row in jobs_res.fetchall() if row.output_asset_id]
            await db.execute(delete(RenderJob).where(RenderJob.batch_id == batch_id))
            await db.execute(delete(RenderBatch).where(RenderBatch.id == batch_id))
            if out_ids:
                await db.execute(delete(Asset).where(Asset.id.in_(out_ids)))
            await db.commit()
