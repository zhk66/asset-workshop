from datetime import date
import hashlib
import json
from pathlib import Path
import shutil
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.main import app
from app.models.ad import AdRejectLog
from app.models.asset import Asset, BannedWord
from app.models.task import Task
from app.services.media_ffmpeg import run_clip_segment_local
from app.services.remix_preflight import ClipCandidate, run_remix_preflight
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


async def test_editor_viral_replication_batch_prompts_and_star_priority_tasks(client: AsyncClient):
    admin_token = await _login(client, "admin", "admin123")
    op_token = await _login(client, "operator", "operator123")
    ed_token = await _login(client, "editor1", "editor123")

    # 1. Editor lists differentiated remix vs generate templates & batch-generates 9 multi-granularity prompts
    t_gen = await client.get("/api/v1/prompts/templates?production_mode=generate", headers={"Authorization": f"Bearer {ed_token}"})
    t_rem = await client.get("/api/v1/prompts/templates?production_mode=remix", headers={"Authorization": f"Bearer {ed_token}"})
    assert t_gen.status_code == 200 and t_rem.status_code == 200
    assert t_gen.json()[0]["code"] != t_rem.json()[0]["code"]

    bp = await client.post(
        "/api/v1/prompts/batch-generate",
        headers={"Authorization": f"Bearer {ed_token}"},
        json={
            "target_title": "爆款膝盖贴原片",
            "product_name": "草本热敷贴",
            "production_mode": "generate",
            "count": 9,
            "granularities": ["coarse", "medium", "fine"],
        },
    )
    assert bp.status_code == 200
    bp_body = bp.json()
    assert len(bp_body["prompts"]) == 9
    assert bp_body["applied_guardrails_count"] >= 5
    assert {p["granularity"] for p in bp_body["prompts"]} == {"coarse", "medium", "fine"}

    # 2. Both Operator (2★ remix) and Admin (5★ generate) dispatch tasks -> 5★ MUST sort above 2★
    a_res = await client.post(
        "/api/v1/assets",
        headers={"Authorization": f"Bearer {op_token}"},
        json={
            "title": "星级排序测试目标片",
            "product_name": "草本热敷贴",
            "asset_type": "external_viral",
            "object_key": f"team_1/external_viral/star_{uuid.uuid4().hex[:8]}.mp4",
        },
    )
    assert a_res.status_code == 201
    asset_id = a_res.json()["id"]
    task_ids: list[int] = []

    try:
        low_res = await client.post(
            "/api/v1/tasks",
            headers={"Authorization": f"Bearer {op_token}"},
            json={
                "title": "2星普通混剪任务",
                "asset_id": asset_id,
                "task_mode": "open",
                "priority_stars": 2,
                "production_mode": "remix",
                "prompt_count": 3,
            },
        )
        assert low_res.status_code == 201
        low_t = low_res.json()
        task_ids.append(low_t["id"])
        assert len(low_t["generated_prompts"]) == 3
        assert low_t["generated_prompts"][0]["production_mode"] == "remix"

        high_res = await client.post(
            "/api/v1/tasks",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={
                "title": "5星特急AI生成复刻任务",
                "asset_id": asset_id,
                "task_mode": "open",
                "priority_stars": 5,
                "production_mode": "generate",
                "prompt_count": 4,
            },
        )
        assert high_res.status_code == 201
        high_t = high_res.json()
        task_ids.append(high_t["id"])
        assert len(high_t["generated_prompts"]) == 4
        assert high_t["generated_prompts"][0]["production_mode"] == "generate"

        pool = (await client.get("/api/v1/tasks?scope=open_pool", headers={"Authorization": f"Bearer {ed_token}"})).json()
        ids_in_order = [t["id"] for t in pool if t["id"] in task_ids]
        assert ids_in_order == [high_t["id"], low_t["id"]]
    finally:
        async with AsyncSessionLocal() as db:
            if task_ids:
                await db.execute(delete(Task).where(Task.id.in_(task_ids)))
            await db.execute(delete(Asset).where(Asset.id == asset_id))
            await db.commit()


def test_flexible_3_slot_remix_and_same_product_hard_guard():
    # 3 slots only (01, 02, 03), all same product "草本热敷贴", 40s each = 120s (in 100-180s) -> OK!
    same_prod_3slots = {
        "01": [ClipCandidate(1, "片1A", "fp_1a", duration_sec=40.0, product_name="草本热敷贴"), ClipCandidate(11, "片1B", "fp_1b", duration_sec=40.0, product_name="草本热敷贴")],
        "02": [ClipCandidate(2, "片2A", "fp_2a", duration_sec=40.0, product_name="草本热敷贴"), ClipCandidate(22, "片2B", "fp_2b", duration_sec=40.0, product_name="草本热敷贴")],
        "03": [ClipCandidate(3, "片3A", "fp_3a", duration_sec=40.0, product_name="草本热敷贴"), ClipCandidate(33, "片3B", "fp_3b", duration_sec=40.0, product_name="草本热敷贴")],
    }
    ok_res = run_remix_preflight(same_prod_3slots, requested_count=2, min_hamming_distance=3, seed=7)
    assert ok_res["ok"] is True
    assert ok_res["active_slots"] == ["01", "02", "03"]
    assert ok_res["generated_count"] == 2
    assert ok_res["combinations"][0]["product_name"] == "草本热敷贴"

    # Mixed products (slot 03 belongs to a DIFFERENT product) -> MUST BE HARD BLOCKED!
    mixed_prod_3slots = {
        "01": [ClipCandidate(1, "热敷贴开场", "fp_1", duration_sec=40.0, product_name="草本热敷贴")],
        "02": [ClipCandidate(2, "热敷贴痛点", "fp_2", duration_sec=40.0, product_name="草本热敷贴")],
        "03": [ClipCandidate(3, "护眼贴演示", "fp_3", duration_sec=40.0, product_name="蒸汽护眼贴")],
    }
    bad_res = run_remix_preflight(mixed_prod_3slots, requested_count=2, min_hamming_distance=1, seed=7)
    assert bad_res["ok"] is False
    assert bad_res["generated_count"] == 0
    assert bad_res["product_mismatch_rejected_count"] == 1
    assert any("同一个产品" in e for e in bad_res["errors"])


async def test_real_ffmpeg_rejected_video_repair_and_health_gate(client: AsyncClient):
    if not REAL_MP4.is_file():
        pytest.skip("Real MP4 sample not found")

    op_token = await _login(client, "operator", "operator123")
    tmp_dir = Path(r"D:\AGY_Work\tmp_media\pytest_repair")
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    repaired_asset_id: int | None = None
    try:
        # Prepare a 10s real test video from user's real MP4
        src_10s = tmp_dir / "rejected_10s.mp4"
        run_clip_segment_local(REAL_MP4, src_10s, start_sec=0.0, end_sec=10.0)

        # Call operator one-click repair endpoint excising violation seconds 00:00-00:02 and 00:06-00:08 (~4s cut -> ~6s left)
        res = await client.post(
            "/api/v1/media/repair-rejected-video",
            headers={"Authorization": f"Bearer {op_token}"},
            data={
                "title": "实测拒审修复正常版",
                "product_name": "草本热敷贴",
                "violation_ranges": "00:00-00:02; 00:06-00:08",
                "color_filter": "warm_clean",
                "subtle_dedup_crop": "true",
                "normalize_audio": "true",
            },
            files={"file": ("rejected_10s.mp4", src_10s.read_bytes(), "video/mp4")},
        )
        assert res.status_code == 201, res.text
        body = res.json()
        repaired_asset_id = body["asset"]["id"]
        rep = body["repair_report"]
        assert rep["healthy"] is True
        assert rep["md5_changed"] is True
        assert rep["after_meta"]["video_codec"] == "h264"
        assert rep["after_meta"]["pix_fmt"] == "yuv420p"
        assert rep["after_meta"]["has_audio"] is True
        assert 4.8 <= rep["after_meta"]["duration_sec"] <= 7.2
        assert "X-Amz-Signature" in body["asset"]["preview_url"]
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        if repaired_asset_id is not None:
            async with AsyncSessionLocal() as db:
                await db.execute(delete(Asset).where(Asset.id == repaired_asset_id))
                await db.commit()


async def test_dedup_guardrails_violation_seconds_and_daily_export(client: AsyncClient):
    op_token = await _login(client, "operator", "operator123")
    secret = get_settings().tencent_ads_webhook_secret

    try:
        # Send the SAME rejection reason TWICE via official signed webhook (with violation time_second & speech)
        payload = json.dumps(
            {
                "account_id": "94604163",
                "account_name": "归档测试账户",
                "dynamic_creative_id": "14814641778",
                "reject_message": "严禁测试重复去重规则点，请修改",
                "reject_info_location": [{"time_second": 3.0}, {"time_second": 30.5}],
                "violation_speech": "00:00-00:03 深圳一女子测试虚构口播",
            },
            ensure_ascii=False,
        ).encode("utf-8")
        sig = hashlib.sha1(payload + secret.encode("utf-8")).hexdigest()

        r1 = await client.post(f"/api/v1/ads/tencent/webhook?signature={sig}", content=payload, headers={"Content-Type": "application/json"})
        assert r1.status_code == 200
        count1 = r1.json()["guardrail_unique_rules"]

        r2 = await client.post(f"/api/v1/ads/tencent/webhook?signature={sig}", content=payload, headers={"Content-Type": "application/json"})
        assert r2.status_code == 200
        # Duplicate rejection reason MUST NOT add a duplicate rule!
        assert r2.json()["guardrail_unique_rules"] == count1

        # Verify violation_time_ranges & violation_speech stored & returned
        rej_list = (await client.get("/api/v1/ads/rejections?uid=94604163", headers={"Authorization": f"Bearer {op_token}"})).json()
        assert rej_list["items"][0]["violation_time_ranges"] == "3.0s; 30.5s"
        assert "深圳一女子" in rej_list["items"][0]["violation_speech"]

        # Trigger daily archive & structured export for today
        today_str = date.today().isoformat()
        exp = await client.get(
            f"/api/v1/ads/daily-export?target_date={today_str}",
            headers={"Authorization": f"Bearer {op_token}"},
        )
        assert exp.status_code == 200
        exp_data = exp.json()
        assert exp_data["date"] == today_str
        assert f"daily_archive/{today_str}" in exp_data["archive_prefix"]
        assert exp_data["summary"]["total_rejects"] >= 2
        assert len(exp_data["top_advice"]) >= 1

        # Direct CSV download returns UTF-8-BOM structured Chinese report with advice
        dl = await client.get(
            f"/api/v1/ads/daily-export?target_date={today_str}&download=true",
            headers={"Authorization": f"Bearer {op_token}"},
        )
        assert dl.status_code == 200
        csv_text = dl.content.decode("utf-8-sig")
        assert "拒审结构化复盘与修改建议" in csv_text
        assert "3.0s; 30.5s" in csv_text
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(AdRejectLog))
            await db.execute(delete(BannedWord).where(BannedWord.source == "tencent_reject"))
            await db.commit()
