import hashlib
import json
from pathlib import Path
import shutil

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.main import app
from app.models.ad import AdDailyMetric, AdRejectLog
from app.models.asset import BannedWord
from app.services.media_ffmpeg import (
    probe_media_file,
    run_clip_segment_local,
    run_concat_videos_local,
    run_extract_bgm_local,
)
from app.services.seed import seed_initial_data
from app.services.tencent_ads import import_tencent_metrics_csv

INPUTS_DIR = Path(r"D:\AGY_Work\inputs")
REAL_XLSX = INPUTS_DIR / "计量治理明细数据_20261204_162600_689(1).xlsx"
REAL_CSV = INPUTS_DIR / "【新版】工作台报表-创意组件-2026-12-03至2026-12-03(2026-12-04+16_39_01).csv"
REAL_MP4 = INPUTS_DIR / "飞书20261204-165838.mp4"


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


async def test_tencent_realtime_webhook_and_real_xlsx_import(client: AsyncClient):
    op_token = await _login(client, "operator", "operator123")
    ed_token = await _login(client, "editor1", "editor123")

    # Editor must be blocked from rejection monitor (403)
    ed_res = await client.get("/api/v1/ads/rejections", headers={"Authorization": f"Bearer {ed_token}"})
    assert ed_res.status_code == 403

    try:
        # 1. Test real-time Tencent Webhook signature verification
        payload_bytes = json.dumps(
            {
                "account_id": "94604163",
                "account_name": "实测实时推送账户",
                "adgroup_id": "162726826857",
                "dynamic_creative_id": "14814641778",
                "component_id": "1974348259878",
                "element_type": "ELEMENT_TYPE_VIDEO",
                "reject_message": "严禁使用绝对化用语断言产品疗效、承诺治愈率",
            },
            ensure_ascii=False,
        ).encode("utf-8")

        bad_wh = await client.post(
            "/api/v1/ads/tencent/webhook?signature=invalid_sig",
            content=payload_bytes,
            headers={"Content-Type": "application/json"},
        )
        assert bad_wh.status_code == 401

        secret = get_settings().tencent_ads_webhook_secret
        valid_sig = hashlib.sha1(payload_bytes + secret.encode("utf-8")).hexdigest()
        ok_wh = await client.post(
            f"/api/v1/ads/tencent/webhook?signature={valid_sig}",
            content=payload_bytes,
            headers={"Content-Type": "application/json"},
        )
        assert ok_wh.status_code == 200
        assert ok_wh.json()["inserted_records"] == 1

        # 2. Import REAL Tencent Ads governance rejection XLSX if present
        if REAL_XLSX.is_file():
            with REAL_XLSX.open("rb") as f:
                up = await client.post(
                    "/api/v1/ads/import-rejects",
                    headers={"Authorization": f"Bearer {op_token}"},
                    files={"file": (REAL_XLSX.name, f.read(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                )
            assert up.status_code == 200, up.text
            assert up.json()["inserted_records"] > 10

        # Query streamlined real-time rejection monitor
        q = await client.get(
            "/api/v1/ads/rejections?uid=94604163",
            headers={"Authorization": f"Bearer {op_token}"},
        )
        assert q.status_code == 200
        body = q.json()
        assert body["total"] >= 1
        assert len(body["top_reasons"]) >= 1
        first = body["items"][0]
        # Verify scientific notation converted cleanly & exact locating IDs present
        assert "E" not in first["account_uid"]
        assert "E" not in first["creative_id"]
        assert first["reject_reason"]
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(AdRejectLog))
            await db.execute(delete(BannedWord).where(BannedWord.source == "tencent_reject"))
            await db.commit()


async def test_real_tencent_csv_metrics_import_and_summary(client: AsyncClient):
    if not REAL_CSV.is_file():
        pytest.skip("Real Tencent CSV sample not found")

    op_token = await _login(client, "operator", "operator123")
    raw_bytes = REAL_CSV.read_bytes()

    try:
        async with AsyncSessionLocal() as db:
            # Import first 300 rows from the real 5MB CSV twice to verify idempotent upsert
            res1 = await import_tencent_metrics_csv(db, team_id=1, file_bytes=raw_bytes, max_rows=300)
            res2 = await import_tencent_metrics_csv(db, team_id=1, file_bytes=raw_bytes, max_rows=300)
        assert res1["imported_rows"] > 100
        assert res2["imported_rows"] == res1["imported_rows"]

        summary = await client.get(
            "/api/v1/ads/metrics/summary?min_cost=1",
            headers={"Authorization": f"Bearer {op_token}"},
        )
        assert summary.status_code == 200
        data = summary.json()
        assert data["total"] > 0
        top = data["items"][0]
        assert top["first_launch_date"] == "2026-12-03"
        assert top["total_cost"] >= 1.0

        trend = await client.get(
            f"/api/v1/ads/metrics/trend?creative_id={top['creative_id']}",
            headers={"Authorization": f"Bearer {op_token}"},
        )
        assert trend.status_code == 200
        assert len(trend.json()) >= 1
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(AdDailyMetric))
            await db.commit()


def test_real_ffmpeg_extract_bgm_clip_and_concat():
    if not REAL_MP4.is_file():
        pytest.skip("Real MP4 sample not found")

    tmp_dir = Path(r"D:\AGY_Work\tmp_media\pytest_ffmpeg")
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    try:
        src_meta = probe_media_file(REAL_MP4)
        assert src_meta["duration_sec"] > 10.0

        # 1. Extract BGM MP3 from real MP4
        bgm_mp3 = tmp_dir / "extracted_bgm.mp3"
        bgm_meta = run_extract_bgm_local(REAL_MP4, bgm_mp3)
        assert bgm_mp3.is_file() and bgm_mp3.stat().st_size > 10000
        assert bgm_meta["duration_sec"] > 10.0

        # 2. Trim two distinct clips from real MP4
        clip1 = tmp_dir / "clip1.mp4"
        clip2 = tmp_dir / "clip2.mp4"
        c1_meta = run_clip_segment_local(REAL_MP4, clip1, start_sec=0.0, end_sec=3.0)
        c2_meta = run_clip_segment_local(REAL_MP4, clip2, start_sec=5.0, end_sec=8.0)
        assert 2.5 <= c1_meta["duration_sec"] <= 3.6
        assert 2.5 <= c2_meta["duration_sec"] <= 3.6

        # 3. Transcode, apply light filter, mix extracted BGM, and concat into finished MP4
        out_mp4 = tmp_dir / "finished_concat.mp4"
        out_meta = run_concat_videos_local(
            input_files=[clip1, clip2],
            output_mp4=out_mp4,
            bgm_file=bgm_mp3,
            color_filter="warm_clean",
            width=720,
            height=1280,
        )
        assert out_mp4.is_file() and out_mp4.stat().st_size > 50000
        assert 5.0 <= out_meta["duration_sec"] <= 7.2
        assert out_meta["width"] == 720
        assert out_meta["height"] == 1280
        assert out_meta["has_audio"] is True
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
