import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.core.database import AsyncSessionLocal
from app.main import app
from app.models.asset import Asset
from app.models.production import RenderBatch, RenderJob
from app.models.task import Task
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


async def _create_mock_asset(
    client: AsyncClient,
    token: str,
    title: str,
    product_name: str,
    duration_sec: float,
    asset_type: str = "raw_clip",
) -> int:
    uid = uuid.uuid4().hex[:8]
    res = await client.post(
        "/api/v1/assets",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "title": title,
            "asset_type": asset_type,
            "category": "大健康",
            "product_name": product_name,
            "object_key": f"team_1/raw_clip/p6_{uid}.mp4",
            "file_md5": f"md5_{uid}",
            "file_size_bytes": 1024,
            "duration_sec": duration_sec,
            "rights_verified": True,
        },
    )
    assert res.status_code == 201, res.text
    return res.json()["id"]


async def test_phase6a_permutation_diff_and_completely_different(client: AsyncClient):
    op_token = await _login(client, "operator", "operator123")
    headers = {"Authorization": f"Bearer {op_token}"}

    created_ids: list[int] = []
    try:
        # 5 same-product clips (30s..36s so 3-5 segments naturally fit 90s-180s) + 1 different-product clip
        durations = [30.0, 32.0, 34.0, 36.0, 38.0]
        same_ids = []
        for idx, dur in enumerate(durations):
            aid = await _create_mock_asset(
                client, op_token, f"P6-热敷贴片段-{idx+1}", "草本热敷贴P6", dur
            )
            same_ids.append(aid)
            created_ids.append(aid)

        other_prod_id = await _create_mock_asset(
            client, op_token, "P6-竞品钙片片段", "竞品液体钙P6", 35.0
        )
        created_ids.append(other_prod_id)

        # 1. Normal multi-element differentiation (changes 2-3 dims, never raw-concat, unique orders in 90-180s)
        r_norm = await client.post(
            "/api/v1/remix/permutation-plan",
            headers=headers,
            json={
                "candidate_asset_ids": same_ids,
                "requested_count": 8,
                "min_segments": 3,
                "max_segments": 5,
                "min_total_duration_sec": 90.0,
                "max_total_duration_sec": 180.0,
                "enforce_duration_guard": True,
                "enforce_same_product": True,
                "completely_different": False,
                "seed": 42,
            },
        )
        assert r_norm.status_code == 200, r_norm.text
        data_norm = r_norm.json()
        assert data_norm["ok"] is True
        assert data_norm["generated_count"] == 8

        seen_orders: set[tuple[int, ...]] = set()
        for combo in data_norm["combinations"]:
            order_tuple = tuple(combo["asset_ids"])
            assert len(set(order_tuple)) == len(order_tuple), "intra-video duplicate detected"
            assert order_tuple not in seen_orders, "duplicate permutation order detected"
            seen_orders.add(order_tuple)
            assert 90.0 <= combo["total_duration_sec"] <= 180.0
            assert combo["product_name"] == "草本热敷贴P6"
            assert 2 <= len(combo["changed_dimensions"]) <= 3
            assert combo["completely_different"] is False
            assert "合规红线" in combo["full_diff_prompt"]

        # 2. 「完全不同」 mode forces subject change + all 5 dimensions
        r_full = await client.post(
            "/api/v1/remix/permutation-plan",
            headers=headers,
            json={
                "candidate_asset_ids": same_ids,
                "requested_count": 4,
                "min_segments": 3,
                "max_segments": 4,
                "completely_different": True,
                "seed": 99,
            },
        )
        assert r_full.status_code == 200, r_full.text
        data_full = r_full.json()
        assert data_full["ok"] is True
        assert data_full["completely_different"] is True
        for combo in data_full["combinations"]:
            assert combo["completely_different"] is True
            assert combo["subject_changed"] is True
            assert set(combo["changed_dimension_keys"]) == {
                "subject",
                "background",
                "action",
                "clothing",
                "age",
            }
            assert "完全不同" in combo["full_diff_prompt"]

        # 3. Same-product hard check blocks mixed-product permutations
        r_mix = await client.post(
            "/api/v1/remix/permutation-plan",
            headers=headers,
            json={
                "candidate_asset_ids": [same_ids[0], same_ids[1], other_prod_id],
                "requested_count": 3,
                "min_segments": 3,
                "max_segments": 3,
                "enforce_same_product": True,
            },
        )
        assert r_mix.status_code == 200, r_mix.text
        data_mix = r_mix.json()
        assert data_mix["ok"] is False
        assert data_mix["product_mismatch_rejected_count"] > 0
        assert any("不同产品" in e for e in data_mix["errors"])
    finally:
        async with AsyncSessionLocal() as db:
            if created_ids:
                await db.execute(delete(Asset).where(Asset.id.in_(created_ids)))
                await db.commit()


async def test_phase6b_otc12_semantic_strict_5_fields_and_isolation(client: AsyncClient):
    op_token = await _login(client, "operator", "operator123")
    headers = {"Authorization": f"Bearer {op_token}"}

    asset_id = await _create_mock_asset(
        client, op_token, "P6-胃部OTC原片", "温和养胃茶", 40.0, asset_type="external_viral"
    )
    try:
        # Run normal 7-segment breakdown first
        r7 = await client.post(f"/api/v1/analyses/{asset_id}/run", headers=headers)
        assert r7.status_code == 200, r7.text
        original_7_segments = r7.json()["segments"]
        assert len(original_7_segments) == 7

        # Run independent Gemma4 OTC 12-station semantic breakdown with exact ASR atomic slices
        sample_slices = [
            {"id": "asr_001", "start_time": "00:00:00", "end_time": "00:00:03", "text": "胃胀气反反复复总不好？"},
            {"id": "asr_002", "start_time": "00:00:03", "end_time": "00:00:07", "text": "其实很多人不是不重视，而是方法选错了。"},
            {"id": "asr_003", "start_time": "00:00:08", "end_time": "00:00:13", "text": "好多粉丝反馈说，喝半个月舒服轻松不少。"},
            {"id": "asr_004", "start_time": "00:00:14", "end_time": "00:00:18", "text": "今天下单买二送一，再送两盒体验装。"},
            {"id": "asr_005", "start_time": "00:00:19", "end_time": "00:00:23", "text": "点击下方小黄车直接去拍。"},
        ]
        r_otc = await client.post(
            f"/api/v1/analyses/{asset_id}/otc12-semantic",
            headers=headers,
            json={"asr_slices": sample_slices, "force": True},
        )
        assert r_otc.status_code == 200, r_otc.text
        otc = r_otc.json()
        assert "严禁" in otc["usage_boundary"]
        stations = otc["stations"]
        assert len(stations) == 5

        expected_keys = {"工位标签", "起始时间", "结束时间", "包含原子切片ID", "工位原文"}
        for st in stations:
            assert set(st.keys()) == expected_keys

        # Check original order & mutual-exclusion priority
        assert [s["工位标签"] for s in stations] == [
            "开头钩子",
            "认知转折",
            "用户证言",
            "促销让利",
            "购买指引",
        ]
        assert stations[0]["起始时间"] == "00:00:00"
        assert stations[-1]["结束时间"] == "00:00:23"

        # Verify strict isolation: original 7-segment breakdown was NOT modified
        r_check = await client.get(f"/api/v1/analyses/{asset_id}", headers=headers)
        assert r_check.status_code == 200
        assert r_check.json()["segments"] == original_7_segments
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(Asset).where(Asset.id == asset_id))
            await db.commit()


async def test_phase6c_two_stage_workflow_canvas_and_rbac(client: AsyncClient):
    op_token = await _login(client, "operator", "operator123")
    ed_token = await _login(client, "editor1", "editor123")

    ref_id = await _create_mock_asset(
        client, op_token, "P6-画布爆款参考片", "草本护膝贴", 120.0, asset_type="external_viral"
    )
    created_batch_ids: list[int] = []
    created_task_ids: list[int] = []
    try:
        # Stage 1: Zero-cost plan + 6-node / 7-edge Product Fan-Out topology
        r1 = await client.post(
            "/api/v1/workflows/stage1-plan",
            headers={"Authorization": f"Bearer {op_token}"},
            json={
                "reference_asset_id": ref_id,
                "product_name": "草本护膝贴",
                "product_image_url": "https://example.com/knee-patch.png",
                "production_mode": "remix",
                "completely_different": True,
                "variant_count": 3,
                "user_instruction": "偏中老年温和真实分享风格",
            },
        )
        assert r1.status_code == 200, r1.text
        s1 = r1.json()
        assert s1["stage"] == "awaiting_stage1_confirm"
        assert s1["completely_different"] is True
        fanout_edges = [e for e in s1["edges"] if e["kind"] == "fanout"]
        assert len(fanout_edges) == 3
        assert {e["target"] for e in fanout_edges} == {"script_rewrite", "keyframe_prompt", "final_video"}

        reverse_node = next(n for n in s1["nodes"] if n["id"] == "prompt_reverse")
        script_node = next(n for n in s1["nodes"] if n["id"] == "script_rewrite")
        assert reverse_node["data"]["editable"] is True
        assert script_node["data"]["editable"] is True

        # Stage 2 (Operator): user edited script accidentally contains banned word "根治" -> risk re-scan catches it + creates batch
        edited_script = script_node["data"]["content"] + "\n人工补充：这产品保证三天根治！"
        r2 = await client.post(
            "/api/v1/workflows/stage2-execute",
            headers={"Authorization": f"Bearer {op_token}"},
            json={
                "reference_asset_id": ref_id,
                "reverse_prompt": reverse_node["data"]["content"],
                "rewritten_script": edited_script,
                "product_name": "草本护膝贴",
                "production_mode": "remix",
                "completely_different": True,
                "variant_count": 2,
                "output_action": "create_batch",
            },
        )
        assert r2.status_code == 200, r2.text
        s2 = r2.json()
        assert s2["stage"] == "stage2_completed"
        assert s2["risk_scan"]["passed"] is False
        assert s2["risk_scan"]["hit_count"] >= 1
        assert "根治" not in s2["risk_scan"]["safe_rewritten_script"]
        assert s2["created_batch_id"] is not None
        created_batch_ids.append(s2["created_batch_id"])
        assert len(s2["keyframes"]) == 2
        assert all(v == "completed" for v in s2["node_statuses"].values())

        # RBAC check: editor CAN run stage1 + stage2 preview_plan, CANNOT dispatch task (403)
        r_ed_forbidden = await client.post(
            "/api/v1/workflows/stage2-execute",
            headers={"Authorization": f"Bearer {ed_token}"},
            json={
                "reference_asset_id": ref_id,
                "reverse_prompt": "test",
                "rewritten_script": "合规日常养护体验分享",
                "output_action": "create_task",
            },
        )
        assert r_ed_forbidden.status_code == 403

        r_ed_ok = await client.post(
            "/api/v1/workflows/stage2-execute",
            headers={"Authorization": f"Bearer {ed_token}"},
            json={
                "reference_asset_id": ref_id,
                "reverse_prompt": "test",
                "rewritten_script": "合规日常养护体验分享",
                "output_action": "preview_plan",
                "variant_count": 2,
            },
        )
        assert r_ed_ok.status_code == 200, r_ed_ok.text
        assert len(r_ed_ok.json()["keyframes"]) == 2
    finally:
        async with AsyncSessionLocal() as db:
            if created_batch_ids:
                await db.execute(delete(RenderJob).where(RenderJob.batch_id.in_(created_batch_ids)))
                await db.execute(delete(RenderBatch).where(RenderBatch.id.in_(created_batch_ids)))
            if created_task_ids:
                await db.execute(delete(Task).where(Task.id.in_(created_task_ids)))
            await db.execute(delete(Asset).where(Asset.id == ref_id))
            await db.commit()


async def test_phase6_fixes_open_pool_two_editors_and_segment_split_preview(client: AsyncClient):
    """Verify: (1) After editor1 claims an open task (1/2), editor2 still sees it in open_pool and claims 2/2;
    (2) Clicking a breakdown segment physically splits pure video MP4 + separated BGM MP3 via FFmpeg."""
    from pathlib import Path
    import httpx
    from app.core.storage import storage
    from app.models.task import AssetClaim

    op_token = await _login(client, "operator", "operator123")
    ed1_token = await _login(client, "editor1", "editor123")
    ed2_token = await _login(client, "editor2", "editor123")
    ed3_token = await _login(client, "editor3", "editor123")

    # Upload a real MP4 to MinIO so FFmpeg segment split runs for real
    real_mp4 = Path(r"D:\AGY_Work\inputs\飞书20261204-165838.mp4")
    uid = uuid.uuid4().hex[:8]
    obj_key = f"team_1/external_viral/seg_split_{uid}.mp4"
    storage.upload_file(str(real_mp4), obj_key, content_type="video/mp4")

    a_res = await client.post(
        "/api/v1/assets",
        headers={"Authorization": f"Bearer {op_token}"},
        json={
            "title": "分镜拆离与双人抢单实测片",
            "asset_type": "external_viral",
            "product_name": "草本护膝贴",
            "object_key": obj_key,
            "duration_sec": 30.0,
            "max_concurrent_claims": 2,
        },
    )
    assert a_res.status_code == 201, a_res.text
    asset_id = a_res.json()["id"]
    task_id = None
    try:
        # 1. Single open-pool task -> editor1 claims (1/2) -> STILL visible to editor2 in open_pool!
        t_res = await client.post(
            "/api/v1/tasks",
            headers={"Authorization": f"Bearer {op_token}"},
            json={"title": "双人可抢开放单", "asset_id": asset_id, "task_mode": "open", "priority_stars": 5},
        )
        assert t_res.status_code == 201, t_res.text
        task_id = t_res.json()["id"]

        c1 = await client.post(f"/api/v1/tasks/{task_id}/claim", headers={"Authorization": f"Bearer {ed1_token}"})
        assert c1.status_code == 200 and c1.json()["active_asset_claims"] == 1

        # editor1 no longer sees it in open_pool (it's in 'mine'), while editor2 STILL sees it in open_pool!
        ed1_pool = (await client.get("/api/v1/tasks?scope=open_pool", headers={"Authorization": f"Bearer {ed1_token}"})).json()
        ed2_pool = (await client.get("/api/v1/tasks?scope=open_pool", headers={"Authorization": f"Bearer {ed2_token}"})).json()
        assert all(t["id"] != task_id for t in ed1_pool)
        assert any(t["id"] == task_id and t["active_asset_claims"] == 1 for t in ed2_pool)

        # editor2 claims the SAME task (2/2) -> OK!
        c2 = await client.post(f"/api/v1/tasks/{task_id}/claim", headers={"Authorization": f"Bearer {ed2_token}"})
        assert c2.status_code == 200 and c2.json()["active_asset_claims"] == 2

        # Both editor1 and editor2 see it in 'mine' as in_progress
        ed1_mine = (await client.get("/api/v1/tasks?scope=mine", headers={"Authorization": f"Bearer {ed1_token}"})).json()
        ed2_mine = (await client.get("/api/v1/tasks?scope=mine", headers={"Authorization": f"Bearer {ed2_token}"})).json()
        assert any(t["id"] == task_id and t["status"] == "in_progress" for t in ed1_mine)
        assert any(t["id"] == task_id and t["status"] == "in_progress" for t in ed2_mine)

        # editor3 tries to claim (3rd) -> blocked 409!
        c3 = await client.post(f"/api/v1/tasks/{task_id}/claim", headers={"Authorization": f"Bearer {ed3_token}"})
        assert c3.status_code == 409

        # editor1 releases -> drops to 1/2, editor2 still holds active claim!
        rel1 = await client.post(f"/api/v1/tasks/{task_id}/release?complete=false", headers={"Authorization": f"Bearer {ed1_token}"})
        assert rel1.status_code == 200 and rel1.json()["active_asset_claims"] == 1

        # 2. Segment split preview (图4): run breakdown then physically split slot 01 into pure MP4 + separated MP3
        an = await client.post(f"/api/v1/analyses/{asset_id}/run", headers={"Authorization": f"Bearer {op_token}"})
        assert an.status_code == 200
        sp = await client.post(
            f"/api/v1/analyses/{asset_id}/segments/01/split-preview",
            headers={"Authorization": f"Bearer {op_token}"},
        )
        assert sp.status_code == 200, sp.text
        sp_data = sp.json()
        assert sp_data["video_url"]
        assert sp_data["has_audio"] is True and sp_data["audio_url"]
        v_check = httpx.get(sp_data["video_url"], timeout=15)
        a_check = httpx.get(sp_data["audio_url"], timeout=15)
        assert v_check.status_code == 200 and len(v_check.content) > 1000
        assert a_check.status_code == 200 and len(a_check.content) > 500

        # 3. Product image upload-url returns preview_url directly (图5)
        up = await client.post(
            "/api/v1/assets/upload-url",
            headers={"Authorization": f"Bearer {op_token}"},
            json={"filename": "prod.png", "asset_type": "product_image", "content_type": "image/png"},
        )
        assert up.status_code == 200 and up.json()["preview_url"]

        # 4. Task edit & delete RBAC: ONLY admin & operator allowed; editor receives 403 权限不足
        ed_patch_forbid = await client.patch(
            f"/api/v1/tasks/{task_id}",
            headers={"Authorization": f"Bearer {ed1_token}"},
            json={"title": "剪辑试图越权修改", "priority_stars": 4},
        )
        assert ed_patch_forbid.status_code == 403 and "权限不足" in ed_patch_forbid.json()["detail"]

        ed_del_forbid = await client.delete(
            f"/api/v1/tasks/{task_id}",
            headers={"Authorization": f"Bearer {ed1_token}"},
        )
        assert ed_del_forbid.status_code == 403 and "权限不足" in ed_del_forbid.json()["detail"]

        op_patch = await client.patch(
            f"/api/v1/tasks/{task_id}",
            headers={"Authorization": f"Bearer {op_token}"},
            json={"title": "双人可抢开放单-已修改", "priority_stars": 4},
        )
        assert op_patch.status_code == 200 and op_patch.json()["title"] == "双人可抢开放单-已修改"

        # 5. Direct download URLs + BGM library save + NAS scanner + distinct products + editor breakdown access
        ed_split = await client.post(
            f"/api/v1/analyses/{asset_id}/segments/01/split-preview",
            headers={"Authorization": f"Bearer {ed1_token}"},
        )
        assert ed_split.status_code == 200 and ed_split.json()["video_download_url"]
        assert sp_data["video_download_url"] and "attachment" in sp_data["video_download_url"]
        assert sp_data["audio_download_url"] and "attachment" in sp_data["audio_download_url"]
        bgm_save = await client.post(
            "/api/v1/bgm",
            headers={"Authorization": f"Bearer {op_token}"},
            json={
                "title": "分镜01实测BGM",
                "object_key": sp_data["audio_object_key"],
                "video_type": "痛点养护",
                "duration_sec": sp_data["duration_sec"],
            },
        )
        assert bgm_save.status_code == 201 and bgm_save.json()["download_url"]
        created_bgm_id = bgm_save.json()["id"]
        await client.delete(f"/api/v1/bgm/{created_bgm_id}", headers={"Authorization": f"Bearer {op_token}"})

        prods = await client.get("/api/v1/assets/products", headers={"Authorization": f"Bearer {op_token}"})
        assert prods.status_code == 200 and "草本护膝贴" in prods.json()
        nas_scan = await client.get(
            "/api/v1/assets/nas-product-clips?product_name=草本护膝贴",
            headers={"Authorization": f"Bearer {op_token}"},
        )
        assert nas_scan.status_code == 200 and len(nas_scan.json()["scanned_roots"]) >= 1

        # 6. Operator deletes task cleanly (204)
        op_del = await client.delete(
            f"/api/v1/tasks/{task_id}",
            headers={"Authorization": f"Bearer {op_token}"},
        )
        assert op_del.status_code == 204
        task_id = None

        # 7. Auto ffprobe duration + per-asset associated BGMs + 3-tier delete approval workflow
        admin_token = await _login(client, "admin", "admin123")
        a_auto = await client.post(
            "/api/v1/assets",
            headers={"Authorization": f"Bearer {op_token}"},
            json={
                "title": "自动探测时长与删除审批实测片",
                "asset_type": "raw_clip",
                "product_name": "草本护膝贴",
                "object_key": obj_key,
                # duration_sec intentionally omitted -> backend ffprobe fills it!
            },
        )
        assert a_auto.status_code == 201
        auto_id = a_auto.json()["id"]
        assert a_auto.json()["duration_sec"] is not None and a_auto.json()["duration_sec"] > 0

        # Associated BGMs endpoint returns saved split BGM cleanly
        bgm_save2 = await client.post(
            "/api/v1/bgm",
            headers={"Authorization": f"Bearer {op_token}"},
            json={
                "title": "关联展开BGM",
                "object_key": sp_data["audio_object_key"],
                "video_type": "痛点养护",
                "mood": f"源自拆解 [asset:{auto_id}]",
            },
        )
        bgm2_id = bgm_save2.json()["id"]
        bgms_for_asset = await client.get(
            f"/api/v1/assets/{auto_id}/bgms",
            headers={"Authorization": f"Bearer {ed1_token}"},
        )
        assert bgms_for_asset.status_code == 200
        assert any(b["id"] == bgm2_id and b["download_url"] for b in bgms_for_asset.json())
        await client.delete(f"/api/v1/bgm/{bgm2_id}", headers={"Authorization": f"Bearer {op_token}"})

        # Operator requests delete -> pending_delete approval message sent to Admin
        req_del = await client.delete(
            f"/api/v1/assets/{auto_id}?reason=测试重复素材清理",
            headers={"Authorization": f"Bearer {op_token}"},
        )
        assert req_del.status_code == 200 and req_del.json()["action"] == "approval_requested"

        # Admin sees it in delete-requests inbox -> rejects first (restores), then approves (deletes)
        inbox = await client.get("/api/v1/assets/delete-requests", headers={"Authorization": f"Bearer {admin_token}"})
        assert inbox.status_code == 200 and any(r["asset_id"] == auto_id for r in inbox.json())

        rej = await client.post(
            f"/api/v1/assets/{auto_id}/approve-delete?approve=false",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert rej.status_code == 200 and rej.json()["action"] == "rejected"

        app_del = await client.post(
            f"/api/v1/assets/{auto_id}/approve-delete?approve=true",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert app_del.status_code == 200 and app_del.json()["action"] == "approved_and_deleted"
    finally:
        async with AsyncSessionLocal() as db:
            if task_id:
                await db.execute(delete(AssetClaim).where(AssetClaim.task_id == task_id))
                await db.execute(delete(Task).where(Task.id == task_id))
            await db.execute(delete(Asset).where(Asset.id == asset_id))
            await db.commit()
