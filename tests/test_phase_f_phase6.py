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
