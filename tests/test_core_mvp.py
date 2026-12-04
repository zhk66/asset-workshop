import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.core.database import AsyncSessionLocal
from app.main import app
from app.models.asset import Asset
from app.models.task import AssetClaim, Task
from app.services.remix_preflight import ClipCandidate, hamming_distance, run_remix_preflight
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


async def _cleanup_asset_and_tasks(asset_id: int) -> None:
    async with AsyncSessionLocal() as db:
        await db.execute(delete(AssetClaim).where(AssetClaim.asset_id == asset_id))
        await db.execute(delete(Task).where(Task.asset_id == asset_id))
        await db.execute(delete(Asset).where(Asset.id == asset_id))
        await db.commit()


async def test_health_live_infra(client: AsyncClient):
    res = await client.get("/api/v1/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok", body
    assert body["services"] == {"postgres": True, "redis": True, "minio": True}


async def test_rbac_isolation_self_lockout_and_frameworks(client: AsyncClient):
    admin_token = await _login(client, "admin", "admin123")
    op_token = await _login(client, "operator", "operator123")
    ed_token = await _login(client, "editor1", "editor123")

    # Editor cannot list or create users
    res_ed_users = await client.get("/api/v1/users", headers={"Authorization": f"Bearer {ed_token}"})
    assert res_ed_users.status_code == 403

    # Operator cannot create users (admin only)
    res_op_create = await client.post(
        "/api/v1/users",
        headers={"Authorization": f"Bearer {op_token}"},
        json={"username": "nope", "display_name": "Nope", "password": "password123", "role": "editor"},
    )
    assert res_op_create.status_code == 403

    # Admin can view users
    res_admin_users = await client.get("/api/v1/users", headers={"Authorization": f"Bearer {admin_token}"})
    assert res_admin_users.status_code == 200
    users = res_admin_users.json()
    assert len(users) >= 5

    # Admin cannot self-demote or self-deactivate
    admin_me = (await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {admin_token}"})).json()
    res_demote = await client.patch(
        f"/api/v1/users/{admin_me['id']}",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"role": "editor"},
    )
    assert res_demote.status_code == 400
    res_disable = await client.patch(
        f"/api/v1/users/{admin_me['id']}",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"is_active": False},
    )
    assert res_disable.status_code == 400

    # Built-in 8 A-G frameworks seeded (4 大健康 + 4 快消品)
    res_fw = await client.get("/api/v1/frameworks", headers={"Authorization": f"Bearer {op_token}"})
    assert res_fw.status_code == 200
    fws = res_fw.json()
    assert len(fws) >= 8
    categories = {f["category"] for f in fws}
    assert {"大健康", "快消品"}.issubset(categories)


async def test_asset_object_key_isolation_and_task_security(client: AsyncClient):
    op_token = await _login(client, "operator", "operator123")
    ed1_token = await _login(client, "editor1", "editor123")
    ed2_token = await _login(client, "editor2", "editor123")

    # Reject cross-team / traversal object_key
    bad_key_res = await client.post(
        "/api/v1/assets",
        headers={"Authorization": f"Bearer {op_token}"},
        json={
            "title": "恶意跨团队路径",
            "asset_type": "raw_clip",
            "object_key": "team_999/raw_clip/hack.mp4",
        },
    )
    assert bad_key_res.status_code == 400

    # Create valid asset and verify editor private task isolation
    up_res = await client.post(
        "/api/v1/assets/upload-url",
        headers={"Authorization": f"Bearer {op_token}"},
        json={"filename": "private_assign.mp4", "asset_type": "raw_clip"},
    )
    a_res = await client.post(
        "/api/v1/assets",
        headers={"Authorization": f"Bearer {op_token}"},
        json={
            "title": "私有指派测试素材",
            "asset_type": "raw_clip",
            "object_key": up_res.json()["object_key"],
        },
    )
    assert a_res.status_code == 201
    asset_id = a_res.json()["id"]

    try:
        # Invalid assignee rejected
        bad_assign = await client.post(
            "/api/v1/tasks",
            headers={"Authorization": f"Bearer {op_token}"},
            json={"title": "非法指派", "asset_id": asset_id, "task_mode": "assigned", "assigned_to": 999999},
        )
        assert bad_assign.status_code == 400

        # Assign specifically to editor1
        ed1_me = (await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {ed1_token}"})).json()
        t_res = await client.post(
            "/api/v1/tasks",
            headers={"Authorization": f"Bearer {op_token}"},
            json={
                "title": "仅限剪辑1的私密指派单",
                "asset_id": asset_id,
                "task_mode": "assigned",
                "assigned_to": ed1_me["id"],
            },
        )
        assert t_res.status_code == 201
        private_task_id = t_res.json()["id"]

        # editor2 requesting scope=all must NOT see editor1's assigned task
        ed2_tasks = (
            await client.get("/api/v1/tasks?scope=all", headers={"Authorization": f"Bearer {ed2_token}"})
        ).json()
        assert all(t["id"] != private_task_id for t in ed2_tasks)
    finally:
        await _cleanup_asset_and_tasks(asset_id)


async def test_presigned_urls_and_two_person_concurrent_claim_lock(client: AsyncClient):
    op_token = await _login(client, "operator", "operator123")
    ed1_token = await _login(client, "editor1", "editor123")
    ed2_token = await _login(client, "editor2", "editor123")
    ed3_token = await _login(client, "editor3", "editor123")

    up_res = await client.post(
        "/api/v1/assets/upload-url",
        headers={"Authorization": f"Bearer {op_token}"},
        json={"filename": "knee_viral.mp4", "asset_type": "external_viral"},
    )
    assert up_res.status_code == 200
    object_key = up_res.json()["object_key"]
    assert "http://192.168.139.128:9000/" in up_res.json()["upload_url"]

    a_res = await client.post(
        "/api/v1/assets",
        headers={"Authorization": f"Bearer {op_token}"},
        json={
            "title": "测试爆款-膝盖痛点口播",
            "asset_type": "external_viral",
            "category": "大健康",
            "slot_hint": "01",
            "object_key": object_key,
            "file_md5": "deadbeef00112233445566778899aabb",
            "max_concurrent_claims": 2,
        },
    )
    assert a_res.status_code == 201
    asset_id = a_res.json()["id"]

    try:
        pv_res = await client.get(
            f"/api/v1/assets/{asset_id}/preview-url",
            headers={"Authorization": f"Bearer {ed1_token}"},
        )
        assert pv_res.status_code == 200
        assert "X-Amz-Signature" in pv_res.json()["preview_url"]

        task_ids = []
        for idx in range(3):
            t_res = await client.post(
                "/api/v1/tasks",
                headers={"Authorization": f"Bearer {op_token}"},
                json={"title": f"并发锁测试任务-{idx+1}", "asset_id": asset_id, "task_mode": "open"},
            )
            assert t_res.status_code == 201
            task_ids.append(t_res.json()["id"])

        # Editor 1 claims task 1 -> OK (1/2)
        c1 = await client.post(f"/api/v1/tasks/{task_ids[0]}/claim", headers={"Authorization": f"Bearer {ed1_token}"})
        assert c1.status_code == 200
        assert c1.json()["active_asset_claims"] == 1

        # Editor 1 tries to claim task 2 on same asset -> blocked (409)
        c1_dup = await client.post(f"/api/v1/tasks/{task_ids[1]}/claim", headers={"Authorization": f"Bearer {ed1_token}"})
        assert c1_dup.status_code == 409

        # Editor 2 claims task 2 -> OK (2/2)
        c2 = await client.post(f"/api/v1/tasks/{task_ids[1]}/claim", headers={"Authorization": f"Bearer {ed2_token}"})
        assert c2.status_code == 200
        assert c2.json()["active_asset_claims"] == 2

        # Editor 3 tries to claim task 3 -> BLOCKED (409)
        c3 = await client.post(f"/api/v1/tasks/{task_ids[2]}/claim", headers={"Authorization": f"Bearer {ed3_token}"})
        assert c3.status_code == 409
        assert "并发幂等锁拦截" in c3.json()["detail"]

        # Editor 1 releases task 1 -> Editor 3 can claim task 3
        rel = await client.post(
            f"/api/v1/tasks/{task_ids[0]}/release?complete=false",
            headers={"Authorization": f"Bearer {ed1_token}"},
        )
        assert rel.status_code == 200
        c3_retry = await client.post(f"/api/v1/tasks/{task_ids[2]}/claim", headers={"Authorization": f"Bearer {ed3_token}"})
        assert c3_retry.status_code == 200
        assert c3_retry.json()["active_asset_claims"] == 2

        # Editor 2 completes task 2 -> repeat submit must be rejected (409) to prevent usage_count inflation
        done2 = await client.post(
            f"/api/v1/tasks/{task_ids[1]}/release?complete=true",
            headers={"Authorization": f"Bearer {ed2_token}"},
        )
        assert done2.status_code == 200
        dup_done2 = await client.post(
            f"/api/v1/tasks/{task_ids[1]}/release?complete=true",
            headers={"Authorization": f"Bearer {ed2_token}"},
        )
        assert dup_done2.status_code == 409

        await client.post(
            f"/api/v1/tasks/{task_ids[2]}/release?complete=true",
            headers={"Authorization": f"Bearer {ed3_token}"},
        )
    finally:
        await _cleanup_asset_and_tasks(asset_id)


def test_remix_preflight_hamming_strict_and_md5_dedup():
    shared_clip = ClipCandidate(asset_id=999, title="跨池实测片", content_fingerprint="md5_shared_clip")
    pools = {
        "01": [ClipCandidate(asset_id=101, title="固定爆款钩子", content_fingerprint="md5_hook_1")],
        "02": [shared_clip, ClipCandidate(202, "痛点2", "md5_202"), ClipCandidate(203, "痛点3", "md5_203")],
        "03": [ClipCandidate(301, "产品1", "md5_301"), ClipCandidate(302, "产品2", "md5_302"), ClipCandidate(303, "产品3", "md5_303")],
        "04": [ClipCandidate(401, "对比1", "md5_401"), ClipCandidate(402, "对比2", "md5_402"), ClipCandidate(403, "对比3", "md5_403")],
        "05": [shared_clip, ClipCandidate(502, "实测2", "md5_502"), ClipCandidate(503, "实测3", "md5_503")],
        "06": [ClipCandidate(601, "价值1", "md5_601"), ClipCandidate(602, "价值2", "md5_602"), ClipCandidate(603, "价值3", "md5_603")],
        "07": [ClipCandidate(701, "收尾1", "md5_701"), ClipCandidate(702, "收尾2", "md5_702"), ClipCandidate(703, "收尾3", "md5_703")],
    }

    report = run_remix_preflight(pools, requested_count=8, min_hamming_distance=4, seed=42)
    assert report["ok"] is True
    assert len(report["cross_slot_duplicates"]) == 1
    assert report["generated_count"] == 8

    combos = [tuple(str(c[s]) for s in ("01", "02", "03", "04", "05", "06", "07")) for c in report["combinations"]]
    for seq in combos:
        assert len(set(seq)) == 7
    for i in range(len(combos)):
        for j in range(i + 1, len(combos)):
            assert hamming_distance(combos[i], combos[j]) >= 4

    # Strict Hamming constraint: when pools are small, NEVER silently downgrade min_hamming_distance
    tiny_pools = {
        "01": [ClipCandidate(1, "A1", "fp_1")],
        "02": [ClipCandidate(2, "B1", "fp_2")],
        "03": [ClipCandidate(3, "C1", "fp_3")],
        "04": [ClipCandidate(4, "D1", "fp_4")],
        "05": [ClipCandidate(5, "E1", "fp_5"), ClipCandidate(55, "E2", "fp_55")],
        "06": [ClipCandidate(6, "F1", "fp_6"), ClipCandidate(66, "F2", "fp_66")],
        "07": [ClipCandidate(7, "G1", "fp_7"), ClipCandidate(77, "G2", "fp_77")],
    }
    strict_report = run_remix_preflight(tiny_pools, requested_count=5, min_hamming_distance=4, seed=1)
    assert strict_report["generated_count"] == 1
    assert any("不暗降约束" in w for w in strict_report["warnings"])
