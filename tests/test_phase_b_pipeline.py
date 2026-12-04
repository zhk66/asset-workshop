import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.core.database import AsyncSessionLocal
from app.main import app
from app.models.asset import Asset, AssetAnalysis
from app.models.production import RenderBatch, RenderJob, Script
from app.services.remix_preflight import ClipCandidate, run_remix_preflight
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


async def test_viral_breakdown_parse_once_reuse_forever_and_rbac(client: AsyncClient):
    op_token = await _login(client, "operator", "operator123")
    ed_token = await _login(client, "editor1", "editor123")

    up = await client.post(
        "/api/v1/assets/upload-url",
        headers={"Authorization": f"Bearer {op_token}"},
        json={"filename": "viral_sample.mp4", "asset_type": "external_viral"},
    )
    a_res = await client.post(
        "/api/v1/assets",
        headers={"Authorization": f"Bearer {op_token}"},
        json={
            "title": "拆解测试爆款-膝盖贴126秒",
            "asset_type": "external_viral",
            "category": "大健康",
            "object_key": up.json()["object_key"],
            "duration_sec": 126.0,
        },
    )
    assert a_res.status_code == 201
    asset_id = a_res.json()["id"]

    try:
        # Editor cannot trigger or view operator breakdown knowledge base
        ed_try = await client.post(
            f"/api/v1/analyses/{asset_id}/run",
            headers={"Authorization": f"Bearer {ed_token}"},
        )
        assert ed_try.status_code == 403

        # First run -> freshly parsed
        r1 = await client.post(
            f"/api/v1/analyses/{asset_id}/run",
            headers={"Authorization": f"Bearer {op_token}"},
        )
        assert r1.status_code == 200
        body1 = r1.json()
        assert body1["reused_from_cache"] is False
        assert len(body1["segments"]) == 7
        assert len(body1["highlights"]["timeline"]) == 7

        # Second run -> reused from DB cache (0 token cost)
        r2 = await client.post(
            f"/api/v1/analyses/{asset_id}/run",
            headers={"Authorization": f"Bearer {op_token}"},
        )
        assert r2.status_code == 200
        assert r2.json()["reused_from_cache"] is True
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(AssetAnalysis).where(AssetAnalysis.asset_id == asset_id))
            await db.execute(delete(Asset).where(Asset.id == asset_id))
            await db.commit()


async def test_script_risk_rewrite_srt_segments_and_bgm_recommend(client: AsyncClient):
    op_token = await _login(client, "operator", "operator123")

    # BGM recommend returns top match for 痛点养护
    bgm_res = await client.get(
        "/api/v1/bgm/recommend?video_type=痛点养护",
        headers={"Authorization": f"Bearer {op_token}"},
    )
    assert bgm_res.status_code == 200
    bgms = bgm_res.json()
    assert len(bgms) >= 3
    assert bgms[0]["match_score"] == 100
    assert "X-Amz-Signature" in bgms[0]["preview_url"]

    # Generate script containing high-risk terms -> caught & rewritten
    gen_res = await client.post(
        "/api/v1/scripts/generate",
        headers={"Authorization": f"Bearer {op_token}"},
        json={
            "title": "合规测试脚本",
            "product_name": "草本热敷贴",
            "target_audience": "膝盖受凉人群",
            "selling_points": "号称根治且绝对有效的温和配方",
            "target_duration_sec": 135,
        },
    )
    assert gen_res.status_code == 201
    script_data = gen_res.json()
    script_id = script_data["id"]

    try:
        hit_terms = {h["term"] for h in script_data["risk_hits"]}
        assert {"根治", "绝对有效"}.issubset(hit_terms)
        assert "根治" not in script_data["rewritten_text"]
        assert "绝对有效" not in script_data["rewritten_text"]
        assert 100.0 <= script_data["estimated_duration_sec"] <= 180.0

        # Synthesize master audio + SRT timeline segments
        syn_res = await client.post(
            f"/api/v1/scripts/{script_id}/synthesize-audio",
            headers={"Authorization": f"Bearer {op_token}"},
        )
        assert syn_res.status_code == 200
        syn = syn_res.json()
        assert len(syn["audio_segments"]) == 7
        assert "-->" in syn["srt_preview"]
        assert syn["duration_within_guard"] is True
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(Script).where(Script.id == script_id))
            await db.commit()


async def test_batch_concurrent_failure_list_retry_and_download_manifest(client: AsyncClient):
    op_token = await _login(client, "operator", "operator123")

    create_res = await client.post(
        "/api/v1/batches",
        headers={"Authorization": f"Bearer {op_token}"},
        json={
            "name": "并发重跑测试批次",
            "batch_type": "lipsync_multi_scene",
            "job_specs": [
                {"variant": 1, "duration_sec": 120, "simulate_fail_once": True},
                {"variant": 2, "duration_sec": 135},
                {"variant": 3, "duration_sec": 150},
            ],
            "postprocess": {
                "transcode_h264_9_16": True,
                "color_filter": "warm_clean",
                "background_prompt": "客厅自然光",
            },
        },
    )
    assert create_res.status_code == 201
    batch = create_res.json()
    batch_id = batch["id"]

    output_asset_ids: list[int] = []
    try:
        assert batch["status"] == "partial_failed"
        assert batch["succeeded_jobs"] == 2
        assert batch["failed_jobs"] == 1
        assert len(batch["failed_list"]) == 1

        # One-click retry all failed jobs
        retry_res = await client.post(
            f"/api/v1/batches/{batch_id}/retry-failed",
            headers={"Authorization": f"Bearer {op_token}"},
        )
        assert retry_res.status_code == 200
        retried = retry_res.json()
        assert retried["retried_count"] == 1
        assert retried["status"] == "completed"
        assert retried["succeeded_jobs"] == 3
        assert retried["failed_jobs"] == 0

        # Bulk download manifest returns 3 presigned MinIO URLs
        dl_res = await client.get(
            f"/api/v1/batches/{batch_id}/download-manifest",
            headers={"Authorization": f"Bearer {op_token}"},
        )
        assert dl_res.status_code == 200
        manifest = dl_res.json()
        assert manifest["count"] == 3
        output_asset_ids = [f["asset_id"] for f in manifest["files"]]
        assert all("X-Amz-Signature" in f["download_url"] for f in manifest["files"])
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(RenderJob).where(RenderJob.batch_id == batch_id))
            await db.execute(delete(RenderBatch).where(RenderBatch.id == batch_id))
            if output_asset_ids:
                await db.execute(delete(Asset).where(Asset.id.in_(output_asset_ids)))
            await db.commit()


def test_remix_preflight_100s_to_180s_hard_duration_guard():
    # Too short: 7 * 10s = 70s (< 100s) -> must be rejected!
    short_pools = {
        f"{i:02d}": [ClipCandidate(i, f"短片{i}", f"fp_s_{i}", duration_sec=10.0)]
        for i in range(1, 8)
    }
    res_short = run_remix_preflight(short_pools, requested_count=2, min_hamming_distance=1, seed=1)
    assert res_short["ok"] is False
    assert res_short["generated_count"] == 0
    assert res_short["duration_rejected_count"] == 1

    # Too long: 7 * 35s = 245s (> 180s) -> must be rejected!
    long_pools = {
        f"{i:02d}": [ClipCandidate(i, f"长片{i}", f"fp_l_{i}", duration_sec=35.0)]
        for i in range(1, 8)
    }
    res_long = run_remix_preflight(long_pools, requested_count=2, min_hamming_distance=1, seed=1)
    assert res_long["ok"] is False
    assert res_long["generated_count"] == 0
    assert res_long["duration_rejected_count"] == 1

    # Valid: 7 * 20s = 140s (in [100s, 180s]) -> accepted!
    valid_pools = {
        f"{i:02d}": [ClipCandidate(i, f"合规片{i}", f"fp_v_{i}", duration_sec=20.0)]
        for i in range(1, 8)
    }
    res_ok = run_remix_preflight(valid_pools, requested_count=1, min_hamming_distance=1, seed=1)
    assert res_ok["ok"] is True
    assert res_ok["generated_count"] == 1
    assert res_ok["combinations"][0]["total_duration_sec"] == 140.0
