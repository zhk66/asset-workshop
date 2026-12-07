from pathlib import Path
import shutil
import tempfile
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image
from sqlalchemy import delete, select

from app.core.database import AsyncSessionLocal
from app.core.storage import storage
from app.main import app
from app.models.asset import Asset, BgmTrack
from app.models.auth import User
from app.models.workflow_v2 import SharedBrollClip
from app.services.seed import seed_initial_data
from app.services.v2_composer import (
    compose_1080p_ad_video,
    plan_abc_shuffled_remix,
    render_top_banner_png,
    split_clips_into_abc_buckets,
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


def test_v2_m2_abc_even_split_remainder_priority_and_3min_discard_guard():
    # 1. Exact remainder rule: 15->5/5/5, 16->6/5/5, 20->7/7/6
    for n, expected in ((15, (5, 5, 5)), (16, (6, 5, 5)), (20, (7, 7, 6))):
        clips = [{"id": i, "title": f"c{i}", "duration_sec": 15.0} for i in range(1, n + 1)]
        b = split_clips_into_abc_buckets(clips, seed=42)
        assert (len(b["A"]), len(b["B"]), len(b["C"])) == expected

    # 2. target_count == 0 -> refuses to mix
    clips3 = [{"id": i, "title": f"c{i}", "duration_sec": 15.0} for i in range(1, 4)]
    with pytest.raises(ValueError):
        plan_abc_shuffled_remix(clips3, target_count=0)

    # 3. Mix of >1min oral clips (75s each -> 3x75 = 225s > 180s) + 15s short clips
    #    Every returned combo MUST be <= 180s; >3min combos are discarded & redrawn!
    mixed = [
        {"id": 1, "title": "口播1", "duration_sec": 75.0},
        {"id": 2, "title": "口播2", "duration_sec": 75.0},
        {"id": 3, "title": "口播3", "duration_sec": 75.0},
        {"id": 4, "title": "短片1", "duration_sec": 15.0},
        {"id": 5, "title": "短片2", "duration_sec": 20.0},
        {"id": 6, "title": "短片3", "duration_sec": 15.0},
        {"id": 7, "title": "短片4", "duration_sec": 25.0},
        {"id": 8, "title": "短片5", "duration_sec": 15.0},
        {"id": 9, "title": "短片6", "duration_sec": 30.0},
    ]
    plan = plan_abc_shuffled_remix(mixed, target_count=12, max_total_duration_sec=180.0, allow_shuffle_order=True, seed=7)
    assert plan["generated_count"] == 12
    assert all(c["total_duration_sec"] <= 180.0 for c in plan["combinations"])
    # Verify shuffled group orders appear (not strictly locked to ABC)
    orders = {c["group_order"] for c in plan["combinations"]}
    assert len(orders) >= 2


def test_v2_m2_pillow_banner_and_1080p_compositor_zero_distortion():
    root = Path(r"D:\AGY_Work\tmp_media")
    root.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="aw_test_comp_", dir=str(root)))
    try:
        # 1. Verify Pillow top banner generation
        banner = render_top_banner_png(tmp / "top.png", badge="正品保障", line1="冰冰瘦福利活动大促", line2="拍一发三")
        assert banner.exists() and banner.stat().st_size > 2000

        # Create dummy transparent bottom compliance PNG (1080x1920)
        bot_png = tmp / "bottom.png"
        Image.new("RGBA", (1080, 1920), (0, 0, 0, 0)).save(str(bot_png))

        src_mp4 = Path(r"D:\AGY_Work\inputs\飞书20261204-165838.mp4")
        out_oral = tmp / "oral_1080p.mp4"
        meta = compose_1080p_ad_video(
            input_videos=[src_mp4],
            output_mp4=out_oral,
            video_style="oral",
            bottom_compliance_png=bot_png,
            top_banner_png=banner,
            subtitle_lines=["我们的冰冰瘦磁疗贴", "厂家直发拍一发三"],
        )
        assert meta["width"] == 1080 and meta["height"] == 1920
        assert meta["video_codec"] == "h264" and meta["pix_fmt"] == "yuv420p"
        assert meta["has_audio"] is True
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


async def test_v2_m2_operator_pool_isolation_abc_run_broll_dedup_and_bgm(client: AsyncClient):
    ed_tok = await _login(client, "editor1", "editor123")
    ed_h = {"Authorization": f"Bearer {ed_tok}"}
    uid = uuid.uuid4().hex[:6]
    prod = f"冰冰瘦M2_{uid}"

    async with AsyncSessionLocal() as db:
        op_user = (await db.execute(select(User).where(User.username == "operator"))).scalar_one()
        admin_user = (await db.execute(select(User).where(User.username == "admin"))).scalar_one()
        op_id, admin_id = op_user.id, admin_user.id

    created_asset_ids: list[int] = []
    broll_id = None
    bgm_id = None

    try:
        # 1. Generate 3 clips for `operator` (15s/20s/15s) and 1 clip for `admin` -> strict pool isolation!
        for dur in (15, 20, 15):
            r = await client.post(
                "/api/v1/studio/pool/generate-420p",
                headers=ed_h,
                json={
                    "operator_id": op_id,
                    "product_name": prod,
                    "duration_bucket": dur,
                    "prompt": f"全程不要字幕，{prod}测试短片{dur}s",
                },
            )
            assert r.status_code == 201, r.text
            created_asset_ids.append(r.json()["id"])

        r_other = await client.post(
            "/api/v1/studio/pool/generate-420p",
            headers=ed_h,
            json={
                "operator_id": admin_id,
                "product_name": prod,
                "duration_bucket": 15,
                "prompt": f"全程不要字幕，给另一个运营的短片",
            },
        )
        assert r_other.status_code == 201
        other_clip_id = r_other.json()["id"]
        created_asset_ids.append(other_clip_id)

        # Operator pool MUST contain ONLY the 3 clips for `operator`, NEVER `other_clip_id`!
        pool_res = await client.get(f"/api/v1/studio/pool?operator_id={op_id}&product_name={prod}", headers=ed_h)
        assert pool_res.status_code == 200
        pool_ids = [c["id"] for c in pool_res.json()]
        assert len(pool_ids) == 3 and other_clip_id not in pool_ids

        # 2. Run Line C ABC 1080p remix (target_count=1, oral style with 2-line auto banner)
        run_res = await client.post(
            "/api/v1/studio/abc-remix/run",
            headers=ed_h,
            json={
                "operator_id": op_id,
                "product_name": prod,
                "target_count": 1,
                "allow_shuffle_order": True,
                "video_style": "oral",
                "top_banner_mode": "text",
                "top_banner_text": {"badge": "正品保障", "line1": f"{prod}福利大促", "line2": "拍一发三"},
                "subtitle_lines": ["真实1080p合成测试"],
            },
        )
        assert run_res.status_code == 201, run_res.text
        run_data = run_res.json()
        assert run_data["generated_count"] == 1
        out0 = run_data["outputs"][0]
        created_asset_ids.append(out0["id"])
        assert out0["width"] == 1080 and out0["height"] == 1920
        assert prod in out0["filename"] and out0["filename"].endswith(".mp4")
        assert other_clip_id not in out0["source_clip_ids"]

        # 3. Shared Product B-roll upload + real FFmpeg reversed 4-layer safe dedup preview
        real_mp4 = Path(r"D:\AGY_Work\inputs\飞书20261204-165838.mp4")
        b_key = f"team_1/broll/test_{uid}.mp4"
        storage.upload_file(str(real_mp4), b_key, content_type="video/mp4")
        br_res = await client.post(
            "/api/v1/studio/broll",
            headers=ed_h,
            json={"product_name": prod, "object_key": b_key, "default_reverse": True, "has_packaging_text": True},
        )
        assert br_res.status_code == 201, br_res.text
        broll_id = br_res.json()["id"]
        assert prod in br_res.json()["title"] and br_res.json()["uploader_name"]

        rev_res = await client.post(f"/api/v1/studio/broll/{broll_id}/preview-dedup?reverse=true", headers=ed_h)
        assert rev_res.status_code == 200, rev_res.text
        rev_data = rev_res.json()
        assert rev_data["reversed"] is True and rev_data["mirrored"] is False
        assert rev_data["width"] == 1080 and rev_data["height"] == 1920

        # 4. Categorized viral BGM upload & filter
        bgm_key = f"team_1/bgm/test_{uid}.mp3"
        storage.put_bytes(bgm_key, b"ID3" + b"\x00" * 512, content_type="audio/mpeg")
        bg_res = await client.post(
            "/api/v1/studio/bgm",
            headers=ed_h,
            json={"title": f"节奏强鼓点_{uid}", "category": "节奏促销", "object_key": bgm_key},
        )
        assert bg_res.status_code == 201, bg_res.text
        bgm_id = bg_res.json()["id"]

        cat_res = await client.get("/api/v1/studio/bgm-categories?category=节奏促销", headers=ed_h)
        assert cat_res.status_code == 200
        assert any(x["id"] == bgm_id for x in cat_res.json()["items"])
    finally:
        async with AsyncSessionLocal() as db:
            if broll_id:
                await db.execute(delete(SharedBrollClip).where(SharedBrollClip.id == broll_id))
            if bgm_id:
                await db.execute(delete(BgmTrack).where(BgmTrack.id == bgm_id))
            if created_asset_ids:
                await db.execute(delete(Asset).where(Asset.id.in_(created_asset_ids)))
            await db.commit()
