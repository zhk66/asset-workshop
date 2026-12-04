from pathlib import Path
import shutil
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.core.database import AsyncSessionLocal
from app.core.storage import storage
from app.main import app
from app.models.asset import Asset
from app.models.production import RenderBatch, RenderJob
from app.models.task import AssetClaim, Task
from app.services.media_ffmpeg import compute_file_md5, run_clip_segment_local
from app.services.seed import seed_initial_data

REAL_MP4 = Path(r"D:\AGY_Work\inputs\飞书20261204-165838.mp4")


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


async def test_e2e_real_ffmpeg_batch_and_retry(client: AsyncClient):
    if not REAL_MP4.is_file():
        pytest.skip("Real MP4 sample not found")

    op_token = await _login(client, "operator", "operator123")
    tmp_dir = Path(r"D:\AGY_Work\tmp_media\pytest_e2e_batch")
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    created_asset_ids: list[int] = []
    batch_id: int | None = None
    try:
        # Prepare 2 short real MP4 clips and upload them to live MinIO
        clip_ids: list[int] = []
        for idx, (s, e) in enumerate([(0.0, 2.5), (4.0, 6.5)], start=1):
            local_clip = tmp_dir / f"c{idx}.mp4"
            meta = run_clip_segment_local(REAL_MP4, local_clip, start_sec=s, end_sec=e)
            obj_key = f"team_1/raw_clip/pytest_e2e_{uuid.uuid4().hex[:8]}.mp4"
            storage.upload_file(str(local_clip), obj_key, content_type="video/mp4")
            a_res = await client.post(
                "/api/v1/assets",
                headers={"Authorization": f"Bearer {op_token}"},
                json={
                    "title": f"E2E实测片段-{idx}",
                    "asset_type": "raw_clip",
                    "object_key": obj_key,
                    "file_md5": compute_file_md5(local_clip),
                    "file_size_bytes": local_clip.stat().st_size,
                    "duration_sec": meta["duration_sec"],
                },
            )
            assert a_res.status_code == 201
            cid = a_res.json()["id"]
            clip_ids.append(cid)
            created_asset_ids.append(cid)

        # Trigger batch with 2 real FFmpeg jobs (1st simulates failure once, 2nd renders real playable MP4 immediately)
        b_res = await client.post(
            "/api/v1/batches",
            headers={"Authorization": f"Bearer {op_token}"},
            json={
                "name": "E2E真实FFmpeg混剪批产",
                "batch_type": "slot_remix",
                "job_specs": [
                    {"asset_ids": clip_ids, "simulate_fail_once": True},
                    {"asset_ids": list(reversed(clip_ids))},
                ],
                "postprocess": {"transcode_h264_9_16": True, "color_filter": "warm_clean"},
            },
        )
        assert b_res.status_code == 201, b_res.text
        batch = b_res.json()
        batch_id = batch["id"]
        assert batch["status"] == "partial_failed"
        assert batch["succeeded_jobs"] == 1
        assert batch["failed_jobs"] == 1

        # One-click retry failed job -> runs real FFmpeg concat and reaches 2/2 completed!
        r_res = await client.post(
            f"/api/v1/batches/{batch_id}/retry-failed",
            headers={"Authorization": f"Bearer {op_token}"},
        )
        assert r_res.status_code == 200, r_res.text
        retried = r_res.json()
        assert retried["status"] == "completed"
        assert retried["succeeded_jobs"] == 2
        assert retried["failed_jobs"] == 0
        for j in retried["jobs"]:
            assert j["output_asset_id"] is not None
            assert "X-Amz-Signature" in j["download_url"]
            created_asset_ids.append(j["output_asset_id"])
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        async with AsyncSessionLocal() as db:
            if batch_id is not None:
                await db.execute(delete(RenderJob).where(RenderJob.batch_id == batch_id))
                await db.execute(delete(RenderBatch).where(RenderBatch.id == batch_id))
            if created_asset_ids:
                await db.execute(delete(Asset).where(Asset.id.in_(created_asset_ids)))
            await db.commit()


async def test_editor_submit_finished_output_and_release_lock(client: AsyncClient):
    op_token = await _login(client, "operator", "operator123")
    ed_token = await _login(client, "editor1", "editor123")

    src_res = await client.post(
        "/api/v1/assets",
        headers={"Authorization": f"Bearer {op_token}"},
        json={
            "title": "剪辑提交测试源片",
            "asset_type": "external_viral",
            "object_key": f"team_1/external_viral/src_{uuid.uuid4().hex[:8]}.mp4",
        },
    )
    assert src_res.status_code == 201
    src_id = src_res.json()["id"]

    fin_res = await client.post(
        "/api/v1/assets",
        headers={"Authorization": f"Bearer {ed_token}"},
        json={
            "title": "剪辑提交测试成片",
            "asset_type": "finished",
            "object_key": f"team_1/finished/fin_{uuid.uuid4().hex[:8]}.mp4",
        },
    )
    assert fin_res.status_code == 201
    fin_id = fin_res.json()["id"]

    task_id: int | None = None
    try:
        t_res = await client.post(
            "/api/v1/tasks",
            headers={"Authorization": f"Bearer {op_token}"},
            json={"title": "成片提交闭环测试", "asset_id": src_id, "task_mode": "open"},
        )
        assert t_res.status_code == 201
        task_id = t_res.json()["id"]

        c_res = await client.post(
            f"/api/v1/tasks/{task_id}/claim",
            headers={"Authorization": f"Bearer {ed_token}"},
        )
        assert c_res.status_code == 200
        assert c_res.json()["active_asset_claims"] == 1

        s_res = await client.post(
            f"/api/v1/tasks/{task_id}/submit-output",
            headers={"Authorization": f"Bearer {ed_token}"},
            json={"output_asset_id": fin_id},
        )
        assert s_res.status_code == 200
        body = s_res.json()
        assert body["status"] == "submitted"
        assert body["output_asset_id"] == fin_id
        assert body["output_asset_title"] == "剪辑提交测试成片"
        assert body["active_asset_claims"] == 0
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(AssetClaim).where(AssetClaim.asset_id == src_id))
            if task_id is not None:
                await db.execute(delete(Task).where(Task.id == task_id))
            await db.execute(delete(Asset).where(Asset.id.in_([src_id, fin_id])))
            await db.commit()


async def test_editor_self_production_with_batch_isolation(client: AsyncClient):
    ed1_token = await _login(client, "editor1", "editor123")
    ed2_token = await _login(client, "editor2", "editor123")

    # Editor1 creates a self-service production batch without claiming any task
    b_res = await client.post(
        "/api/v1/batches",
        headers={"Authorization": f"Bearer {ed1_token}"},
        json={
            "name": "剪辑1自主制作批次",
            "batch_type": "lipsync_multi_scene",
            "job_specs": [{"variant": 1, "duration_sec": 125}],
        },
    )
    assert b_res.status_code == 201, b_res.text
    batch_id = b_res.json()["id"]
    out_ids = [j["output_asset_id"] for j in b_res.json()["jobs"] if j.get("output_asset_id")]

    try:
        # Editor1 sees own batch; Editor2 is blocked (403) from Editor1's private batch
        own = await client.get(f"/api/v1/batches/{batch_id}", headers={"Authorization": f"Bearer {ed1_token}"})
        assert own.status_code == 200
        other = await client.get(f"/api/v1/batches/{batch_id}", headers={"Authorization": f"Bearer {ed2_token}"})
        assert other.status_code == 403

        # Editor still strictly blocked from operator ads/scripts/analyses/users
        assert (await client.get("/api/v1/ads/rejections", headers={"Authorization": f"Bearer {ed1_token}"})).status_code == 403
        assert (await client.get("/api/v1/scripts", headers={"Authorization": f"Bearer {ed1_token}"})).status_code == 403
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(RenderJob).where(RenderJob.batch_id == batch_id))
            await db.execute(delete(RenderBatch).where(RenderBatch.id == batch_id))
            if out_ids:
                await db.execute(delete(Asset).where(Asset.id.in_(out_ids)))
            await db.commit()
