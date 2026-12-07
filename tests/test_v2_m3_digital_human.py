from pathlib import Path
import subprocess
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from app.core.database import AsyncSessionLocal
from app.core.storage import storage
from app.main import app
from app.models.asset import Asset
from app.models.auth import User
from app.models.workflow_v2 import AvatarProfile, SharedBrollClip
from app.services.media_ffmpeg import resolve_media_bin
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


def _make_sample_video(path: Path, color: str = "0x1d4ed8", dur: int = 4) -> None:
    ffmpeg = resolve_media_bin("ffmpeg")
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s=480x854:r=25:d={dur}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=44100:duration={dur}",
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
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr


async def test_m3_digital_human_batch_dual_broll_5_cap_80s_warn_and_zip_download(client: AsyncClient, tmp_path: Path):
    ed1_tok = await _login(client, "editor1", "editor123")
    ed2_tok = await _login(client, "editor2", "editor123")
    ed1_h = {"Authorization": f"Bearer {ed1_tok}"}
    ed2_h = {"Authorization": f"Bearer {ed2_tok}"}
    uid = uuid.uuid4().hex[:6]
    prod = f"护膝磁疗贴_{uid}"

    async with AsyncSessionLocal() as db:
        op_id = (await db.execute(select(User.id).where(User.username == "operator"))).scalar_one()

    avatar_ids: list[int] = []
    broll_ids: list[int] = []
    output_ids: list[int] = []

    try:
        # 1. Upload 3 shared digital human avatars + 1 public product B-roll + 1 editor1 private pain B-roll
        for idx, col in enumerate(["0x1d4ed8", "0x0f766e", "0x7c3aed"], start=1):
            vp = tmp_path / f"av_{idx}.mp4"
            _make_sample_video(vp, color=col, dur=3)
            key = f"team_1/digital_human/avatar_video/test_av_{uid}_{idx}.mp4"
            storage.upload_file(str(vp), key, content_type="video/mp4")
            r = await client.post(
                "/api/v1/studio/digital-human/profiles",
                headers=ed1_h,
                json={"name": f"数字人主播{idx}_{uid}", "profile_type": "avatar_video", "object_key": key, "gender": "女"},
            )
            assert r.status_code == 201, r.text
            avatar_ids.append(r.json()["id"])

        prod_b_mp4 = tmp_path / "prod_broll.mp4"
        pain_b_mp4 = tmp_path / "pain_broll.mp4"
        _make_sample_video(prod_b_mp4, color="0xb45309", dur=3)
        _make_sample_video(pain_b_mp4, color="0xbe123c", dur=3)
        pub_key = f"team_1/broll/public/dh_prod_{uid}.mp4"
        priv_key = f"team_1/broll/private/dh_pain_{uid}.mp4"
        storage.upload_file(str(prod_b_mp4), pub_key, content_type="video/mp4")
        storage.upload_file(str(pain_b_mp4), priv_key, content_type="video/mp4")

        r_pub = await client.post(
            "/api/v1/studio/broll",
            headers=ed1_h,
            json={"product_name": prod, "library_type": "product_public", "object_key": pub_key},
        )
        assert r_pub.status_code == 201
        pub_broll_id = r_pub.json()["id"]
        broll_ids.append(pub_broll_id)

        r_priv = await client.post(
            "/api/v1/studio/broll",
            headers=ed1_h,
            json={"product_name": prod, "library_type": "pain_private", "object_key": priv_key},
        )
        assert r_priv.status_code == 201
        priv_broll_id = r_priv.json()["id"]
        broll_ids.append(priv_broll_id)

        # 2. Hard cap <= 5 avatars per batch (6 avatars -> 400)
        too_many = await client.post(
            "/api/v1/studio/digital-human/batch-generate",
            headers=ed1_h,
            json={
                "operator_id": op_id,
                "product_name": prod,
                "avatar_profile_ids": [1, 2, 3, 4, 5, 6],
                "text_mode": "shared",
                "shared_script_text": "测试超限",
                "use_live_tts": False,
            },
        )
        assert too_many.status_code == 400

        # 3. Preview Option-A B-roll plan + >80s warning check
        long_script = "膝盖受凉酸痛反复困扰很多人，打开药盒拿出磁疗贴每天使用很方便。" * 15
        prev_long = await client.post(
            "/api/v1/studio/digital-human/preview-broll-plan",
            headers=ed1_h,
            json={"product_name": prod, "script_text": long_script, "speech_rate": 1.08},
        )
        assert prev_long.status_code == 200, prev_long.text
        pl_data = prev_long.json()
        assert pl_data["exceeds_80s_warning"] is True
        assert pl_data["duration_warning"]
        kinds = {s["kind"] for s in pl_data["planned_slots"]}
        assert "product" in kinds and "pain" in kinds

        # 4. Editor2 CANNOT use Editor1's private pain B-roll in manual mode (403)
        steal = await client.post(
            "/api/v1/studio/digital-human/batch-generate",
            headers=ed2_h,
            json={
                "operator_id": op_id,
                "product_name": prod,
                "avatar_profile_ids": [avatar_ids[0]],
                "text_mode": "shared",
                "shared_script_text": "膝盖酸痛困扰，打开药盒拿出磁疗贴每天使用轻松很多。",
                "broll_mode": "manual",
                "manual_broll_slots": [{"start_sec": 1.0, "duration_sec": 2.0, "broll_clip_id": priv_broll_id, "kind": "pain"}],
                "use_live_tts": False,
            },
        )
        assert steal.status_code == 403

        # 5. Batch generate 3 digital humans with 1 shared script + tight breath-removed voiceover + auto dual B-roll
        gen = await client.post(
            "/api/v1/studio/digital-human/batch-generate",
            headers=ed1_h,
            json={
                "operator_id": op_id,
                "product_name": prod,
                "avatar_profile_ids": avatar_ids,
                "text_mode": "shared",
                "shared_script_text": "换季膝盖老是酸痛困扰难受怎么办？别再用老办法踩坑了！打开药盒拿出草本磁疗贴，每天睡前使用一贴，厂家正品实拍体验很轻松！",
                "speech_rate": 1.08,
                "trim_breath_pauses": True,
                "broll_mode": "auto",
                "broll_clip_duration_sec": 3.0,
                "top_banner_mode": "text",
                "top_banner_text": {"badge": "正品保障", "line1": f"{prod}福利大促", "line2": "拍一发三"},
                "use_live_tts": False,
            },
        )
        assert gen.status_code == 201, gen.text
        g_data = gen.json()
        assert g_data["generated_count"] == 3
        for out in g_data["outputs"]:
            output_ids.append(out["id"])
            assert out["width"] == 1080 and out["height"] == 1920
            assert out["health_check"]["passed"] is True
            assert out["clean_pack_download_url"]
            assert len(out["broll_slots"]) >= 1

        # 6. 1-click ZIP batch download of all 3 generated outputs
        z_res = await client.post(
            "/api/v1/studio/digital-human/batch-download-zip",
            headers=ed1_h,
            json={"asset_ids": output_ids, "zip_name": f"dh_batch_{uid}.zip"},
        )
        assert z_res.status_code == 200, z_res.text
        z_data = z_res.json()
        assert z_data["file_count"] == 3 and z_data["zip_download_url"]
    finally:
        async with AsyncSessionLocal() as db:
            if output_ids:
                await db.execute(delete(Asset).where(Asset.id.in_(output_ids)))
            if broll_ids:
                await db.execute(delete(SharedBrollClip).where(SharedBrollClip.id.in_(broll_ids)))
            if avatar_ids:
                await db.execute(delete(AvatarProfile).where(AvatarProfile.id.in_(avatar_ids)))
            await db.commit()
