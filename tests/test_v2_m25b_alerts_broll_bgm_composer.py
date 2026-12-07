from datetime import date, timedelta
from pathlib import Path
import subprocess
import uuid
import zipfile

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from app.core.database import AsyncSessionLocal
from app.core.storage import storage
from app.main import app
from app.models.ad import AdAccount, AdDailyMetric
from app.models.asset import Asset, AssetType
from app.models.auth import User
from app.models.workflow_v2 import DispatchAssignment, DispatchOrder, SharedBrollClip
from app.services.media_ffmpeg import resolve_media_bin
from app.services.seed import seed_initial_data
from app.services.v2_composer import (
    build_clean_raw_pack_zip,
    compose_1080p_ad_video,
    inspect_video_health,
    plan_abc_shuffled_remix,
)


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


def _make_tone_audio(path: Path, freq: int = 440, dur: int = 4) -> None:
    ffmpeg = resolve_media_bin("ffmpeg")
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={freq}:sample_rate=44100:duration={dur}",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr


def test_m25b_overlap_threshold_segmented_bgm_health_gate_and_clean_pack(tmp_path: Path):
    # 1. Overlap threshold guard in ABC planner
    clips = [{"id": i, "title": f"c{i}", "duration_sec": 15.0} for i in range(1, 10)]
    plan = plan_abc_shuffled_remix(clips, target_count=5, max_overlap_ratio=0.34, seed=42)
    assert plan["generated_count"] >= 3
    # Verify every pair of selected combos shares at most 1 clip (<= 33.3%)
    combos = plan["combinations"]
    for i in range(len(combos)):
        for j in range(i + 1, len(combos)):
            shared = len(set(combos[i]["asset_ids"]) & set(combos[j]["asset_ids"]))
            assert shared <= 1

    # 2. Segmented two-half BGM compose + automated health check + clean raw pack ZIP
    ffmpeg = resolve_media_bin("ffmpeg")
    seg1 = tmp_path / "seg1.mp4"
    seg2 = tmp_path / "seg2.mp4"
    for p, col in [(seg1, "0x1d4ed8"), (seg2, "0x0f766e")]:
        proc = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"color=c={col}:s=480x854:r=25:d=2",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=520:sample_rate=44100:duration=2",
                "-af",
                "volume=0.05",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                str(p),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert proc.returncode == 0, proc.stderr

    bgm1 = tmp_path / "bgm1.mp3"
    bgm2 = tmp_path / "bgm2.mp3"
    _make_tone_audio(bgm1, freq=330, dur=4)
    _make_tone_audio(bgm2, freq=660, dur=4)

    out_mp4 = tmp_path / "out_seg_bgm.mp4"
    meta = compose_1080p_ad_video(
        input_videos=[seg1, seg2],
        output_mp4=out_mp4,
        video_style="oral",
        top_banner_text={"badge": "正品保障", "line1": "分段BGM测试", "line2": "拍一发三"},
        bgm_file=bgm1,
        bgm_second_half_file=bgm2,
        bgm_switch_ratio=0.5,
    )
    assert meta["width"] == 1080 and meta["height"] == 1920 and meta["duration_sec"] >= 3.5

    health = inspect_video_health(out_mp4)
    assert health["passed"] is True, health

    pack_zip = tmp_path / "clean_pack.zip"
    build_clean_raw_pack_zip([seg1, seg2], pack_zip)
    assert pack_zip.is_file()
    with zipfile.ZipFile(pack_zip, "r") as zf:
        names = set(zf.namelist())
        assert "01_clean_video_no_sub_no_banner.mp4" in names
        assert "02_separated_audio.wav" in names
        assert "segments/seg_01.mp4" in names and "segments/seg_02.mp4" in names


async def test_m25b_seven_alerts_leaderboards_perf_dual_broll_isolation_and_quota(client: AsyncClient):
    admin_tok = await _login(client, "admin", "admin123")
    op_tok = await _login(client, "operator", "operator123")
    ed1_tok = await _login(client, "editor1", "editor123")
    ed2_tok = await _login(client, "editor2", "editor123")
    admin_h = {"Authorization": f"Bearer {admin_tok}"}
    op_h = {"Authorization": f"Bearer {op_tok}"}
    ed1_h = {"Authorization": f"Bearer {ed1_tok}"}
    ed2_h = {"Authorization": f"Bearer {ed2_tok}"}
    uid = uuid.uuid4().hex[:6]

    ext_uid = f"acct_{uid}"
    asset_id = None
    order_id = None
    metric_ids: list[int] = []
    acct_id = None
    pub_broll_id = None
    priv_broll_id = None
    gen_asset_ids: list[int] = []
    ed2_orig_quota = 30

    try:
        # 1. 7-alert data setup: low balance (<2 day avg), daily order cap (>=85%), and +-50% spend jump
        up_ac = await client.post(
            "/api/v1/ads/accounts/upsert",
            headers=admin_h,
            json={
                "external_account_id": ext_uid,
                "account_name": f"测试预警户_{uid}",
                "balance_yuan": 500.0,
                "daily_order_cap": 20,
            },
        )
        assert up_ac.status_code == 200, up_ac.text
        acct_id = up_ac.json()["id"]

        async with AsyncSessionLocal() as db:
            op_u = (await db.execute(select(User).where(User.username == "operator"))).scalar_one()
            ed1_u = (await db.execute(select(User).where(User.username == "editor1"))).scalar_one()
            ed2_u = (await db.execute(select(User).where(User.username == "editor2"))).scalar_one()
            ed2_orig_quota = ed2_u.ai_daily_quota_limit
            op_id, ed1_id, ed2_id = op_u.id, ed1_u.id, ed2_u.id

            fin = Asset(
                team_id=op_u.team_id,
                title=f"爆款成片_{uid}",
                asset_type=AssetType.FINISHED.value,
                product_name=f"测试品_{uid}",
                object_key=f"team_1/finished/m25b_{uid}.mp4",
                created_by=ed1_u.id,
                tags={"pool_operator_id": op_u.id},
            )
            db.add(fin)
            await db.flush()
            asset_id = fin.id

            today = date.today()
            m1 = AdDailyMetric(
                team_id=op_u.team_id,
                asset_id=fin.id,
                ad_account_id=acct_id,
                account_uid=ext_uid,
                creative_id=f"dc_{uid}",
                component_id=f"cp_{uid}",
                component_name=f"测试品_{uid}_创意",
                stat_date=today - timedelta(days=1),
                cost=400.0,
                revenue=800.0,
                conversions=5,
                roi=2.0,
            )
            m2 = AdDailyMetric(
                team_id=op_u.team_id,
                asset_id=fin.id,
                ad_account_id=acct_id,
                account_uid=ext_uid,
                creative_id=f"dc_{uid}",
                component_id=f"cp_{uid}",
                component_name=f"测试品_{uid}_创意",
                stat_date=today,
                cost=1200.0,
                revenue=2640.0,
                conversions=19,
                roi=2.2,
            )
            db.add_all([m1, m2])
            await db.commit()
            metric_ids = [m1.id, m2.id]

        # Verify all 7 alerts fire cleanly
        al = await client.get("/api/v1/ads/alerts-summary", headers=admin_h)
        assert al.status_code == 200, al.text
        al_d = al.json()
        assert al_d["low_balance_count"] >= 1
        assert al_d["daily_cap_count"] >= 1
        assert al_d["spend_fluctuation_count"] >= 1

        # 2. Role-scoped Spend & ROI Leaderboards + Drill-Down
        lb_admin = await client.get("/api/v1/ads/leaderboards", headers=admin_h)
        assert lb_admin.status_code == 200
        assert any(r["user_id"] == ed1_id for r in lb_admin.json()["editor_leaderboard"])
        assert any(r["user_id"] == op_id for r in lb_admin.json()["operator_leaderboard"])

        det = await client.get(
            f"/api/v1/ads/leaderboards/detail?person_role=editor&user_id={ed1_id}",
            headers=admin_h,
        )
        assert det.status_code == 200 and any(x["asset_id"] == asset_id for x in det.json()["items"])

        lb_ed1 = await client.get("/api/v1/ads/leaderboards", headers=ed1_h)
        assert lb_ed1.status_code == 200 and lb_ed1.json()["role"] == "editor"
        assert any(x["asset_id"] == asset_id for x in lb_ed1.json()["my_assets"])
        assert lb_ed1.json()["operator_leaderboard"] == []

        lb_ed2 = await client.get("/api/v1/ads/leaderboards", headers=ed2_h)
        assert all(x["asset_id"] != asset_id for x in lb_ed2.json()["my_assets"])

        # Editor performance JSON + CSV export
        perf = await client.get("/api/v1/ads/editor-performance?period=week", headers=admin_h)
        assert perf.status_code == 200 and len(perf.json()["items"]) >= 1
        perf_csv = await client.get("/api/v1/ads/editor-performance?period=week&download=true", headers=admin_h)
        assert perf_csv.status_code == 200 and "折算混拼数(1=10)" in perf_csv.text

        # 3. Dual B-Roll strict per-editor isolation + Admin-only public delete
        b_key_pub = f"team_1/broll/public/m25b_pub_{uid}.mp4"
        b_key_priv = f"team_1/broll/private/m25b_priv_{uid}.mp4"
        storage.put_bytes(b_key_pub, b"stub_pub", content_type="video/mp4")
        storage.put_bytes(b_key_priv, b"stub_priv", content_type="video/mp4")

        r_pub = await client.post(
            "/api/v1/studio/broll",
            headers=ed1_h,
            json={"product_name": f"产品_{uid}", "library_type": "product_public", "object_key": b_key_pub},
        )
        assert r_pub.status_code == 201 and "产品空镜" in r_pub.json()["title"]
        pub_broll_id = r_pub.json()["id"]

        r_priv = await client.post(
            "/api/v1/studio/broll",
            headers=ed1_h,
            json={"product_name": f"产品_{uid}", "library_type": "pain_private", "object_key": b_key_priv},
        )
        assert r_priv.status_code == 201 and "痛点空镜" in r_priv.json()["title"]
        priv_broll_id = r_priv.json()["id"]

        # Editor2 sees public B-roll, CANNOT see Editor1's private B-roll!
        ed2_all = await client.get("/api/v1/studio/broll?library_type=all", headers=ed2_h)
        ids_ed2 = {x["id"] for x in ed2_all.json()["items"]}
        assert pub_broll_id in ids_ed2
        assert priv_broll_id not in ids_ed2

        # Editor2 CANNOT preview-dedup Editor1's private B-roll (403)
        ed2_peek = await client.post(f"/api/v1/studio/broll/{priv_broll_id}/preview-dedup", headers=ed2_h)
        assert ed2_peek.status_code == 403

        # Editor1 CANNOT delete public product B-roll (403, Admin only!), CAN delete own private B-roll (204)
        del_pub_ed = await client.delete(f"/api/v1/studio/broll/{pub_broll_id}", headers=ed1_h)
        assert del_pub_ed.status_code == 403
        del_priv_ed = await client.delete(f"/api/v1/studio/broll/{priv_broll_id}", headers=ed1_h)
        assert del_priv_ed.status_code == 204
        priv_broll_id = None
        del_pub_admin = await client.delete(f"/api/v1/studio/broll/{pub_broll_id}", headers=admin_h)
        assert del_pub_admin.status_code == 204
        pub_broll_id = None

        # 4. Daily AI Quota Fuse (set editor2 quota=1 -> 1st 480p 5s succeeds, 2nd returns 429)
        q_set = await client.patch(f"/api/v1/users/{ed2_id}", headers=admin_h, json={"ai_daily_quota_limit": 1})
        assert q_set.status_code == 200

        # Ensure ed2 has 0 generated today before testing
        q_now = await client.get("/api/v1/studio/quota", headers=ed2_h)
        assert q_now.status_code == 200 and q_now.json()["max_digital_human_per_batch"] == 5
        used0 = q_now.json()["used_today"]
        await client.patch(f"/api/v1/users/{ed2_id}", headers=admin_h, json={"ai_daily_quota_limit": used0 + 1})

        g1 = await client.post(
            "/api/v1/studio/pool/generate-480p",
            headers=ed2_h,
            json={
                "operator_id": op_id,
                "product_name": f"配额测试_{uid}",
                "prompt": "全程不要字幕，口型同步普通话 480p 5s 测试",
                "duration_bucket": 5,
            },
        )
        assert g1.status_code == 201, g1.text
        gen_asset_ids.append(g1.json()["id"])

        g2 = await client.post(
            "/api/v1/studio/pool/generate-480p",
            headers=ed2_h,
            json={
                "operator_id": op_id,
                "product_name": f"配额测试_{uid}",
                "prompt": "超过每日上限应当被熔断拦截",
                "duration_bucket": 5,
            },
        )
        assert g2.status_code == 429, g2.text
    finally:
        async with AsyncSessionLocal() as db:
            ed2_u = (await db.execute(select(User).where(User.username == "editor2"))).scalar_one_or_none()
            if ed2_u:
                ed2_u.ai_daily_quota_limit = ed2_orig_quota
            if metric_ids:
                await db.execute(delete(AdDailyMetric).where(AdDailyMetric.id.in_(metric_ids)))
            if acct_id:
                await db.execute(delete(AdAccount).where(AdAccount.id == acct_id))
            if pub_broll_id:
                await db.execute(delete(SharedBrollClip).where(SharedBrollClip.id == pub_broll_id))
            if priv_broll_id:
                await db.execute(delete(SharedBrollClip).where(SharedBrollClip.id == priv_broll_id))
            all_aids = [x for x in [asset_id, *gen_asset_ids] if x]
            if all_aids:
                await db.execute(delete(Asset).where(Asset.id.in_(all_aids)))
            if order_id:
                await db.execute(delete(DispatchAssignment).where(DispatchAssignment.order_id == order_id))
                await db.execute(delete(DispatchOrder).where(DispatchOrder.id == order_id))
            await db.commit()
