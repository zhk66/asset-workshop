from datetime import datetime, timedelta, timezone
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from app.core.database import AsyncSessionLocal
from app.core.security import hash_password
from app.main import app
from app.models.asset import Asset, AssetType
from app.models.auth import User, UserRole
from app.models.workflow_v2 import (
    ComplianceTaboo,
    DispatchAssignment,
    DispatchOrder,
    DownloadApprovalRequest,
    Notification,
    OperatorProduct,
    ProductMaster,
)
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


async def test_m25a_group_isolation_and_two_tier_products_and_taboos(client: AsyncClient):
    admin_tok = await _login(client, "admin", "admin123")
    op1_tok = await _login(client, "operator", "operator123")
    admin_h = {"Authorization": f"Bearer {admin_tok}"}
    op1_h = {"Authorization": f"Bearer {op1_tok}"}
    uid = uuid.uuid4().hex[:6]

    op2_id = None
    ed_g2_id = None
    master_id = None
    prod_id = None
    order_g2_id = None
    taboo_ids: list[int] = []

    try:
        # 1. Admin creates Group-2 operator and editor
        r_op2 = await client.post(
            "/api/v1/users",
            headers=admin_h,
            json={
                "username": f"op_g2_{uid}",
                "display_name": "二组运营",
                "password": "password123",
                "role": "operator",
                "group_name": "运营二组",
            },
        )
        assert r_op2.status_code == 201, r_op2.text
        op2_id = r_op2.json()["id"]

        r_ed2 = await client.post(
            "/api/v1/users",
            headers=admin_h,
            json={
                "username": f"ed_g2_{uid}",
                "display_name": "二组剪辑",
                "password": "password123",
                "role": "editor",
                "group_name": "运营二组",
            },
        )
        assert r_ed2.status_code == 201, r_ed2.text
        ed_g2_id = r_ed2.json()["id"]
        op2_tok = await _login(client, f"op_g2_{uid}", "password123")
        op2_h = {"Authorization": f"Bearer {op2_tok}"}

        # 2. Strict group isolation: op1 (运营一组) CANNOT see or dispatch to ed_g2 (运营二组)
        u_list_op1 = await client.get("/api/v1/users", headers=op1_h)
        assert all(u["id"] != ed_g2_id for u in u_list_op1.json())

        cross_res = await client.post(
            "/api/v1/dispatches",
            headers=op1_h,
            json={
                "project_name": f"跨组测试_{uid}",
                "demand_type": "AI待爆开头",
                "video_link": "",
                "editor_ids": [ed_g2_id],
            },
        )
        assert cross_res.status_code == 403, cross_res.text

        # Group-2 operator creates an order; Group-1 operator CANNOT see it even with scope=all
        g2_order = await client.post(
            "/api/v1/dispatches",
            headers=op2_h,
            json={
                "project_name": f"二组机密单_{uid}",
                "demand_type": "AI待爆开头",
                "video_link": "",
                "editor_ids": [ed_g2_id],
            },
        )
        assert g2_order.status_code == 201, g2_order.text
        order_g2_id = g2_order.json()["id"]

        op1_orders = await client.get("/api/v1/dispatches?scope=all", headers=op1_h)
        assert all(o["id"] != order_g2_id for o in op1_orders.json())

        admin_orders = await client.get("/api/v1/dispatches?group_name=运营二组", headers=admin_h)
        assert any(o["id"] == order_g2_id for o in admin_orders.json())

        # Admin can move user to another group
        mv = await client.patch(
            f"/api/v1/users/{ed_g2_id}",
            headers=admin_h,
            json={"group_name": "运营三组"},
        )
        assert mv.status_code == 200 and mv.json()["group_name"] == "运营三组"

        # 3. Two-tier product library + bottom compliance PNG approval + top banner library
        m_res = await client.post(
            "/api/v1/products/masters",
            headers=admin_h,
            json={
                "name": f"主档护膝贴_{uid}",
                "category": "大健康",
                "primary_symptom": "膝盖",
                "break_even_roi": 1.9,
                "bottom_compliance_png_key": f"team_1/products/master_{uid}.png",
            },
        )
        assert m_res.status_code == 201, m_res.text
        master_id = m_res.json()["id"]

        p_res = await client.post(
            "/api/v1/products",
            headers=op1_h,
            json={
                "master_product_id": master_id,
                "name": f"主档护膝贴_{uid}",
                "appearance_desc": "蓝白盒装",
                "bottom_compliance_png_key": f"team_1/products/op_pending_{uid}.png",
                "top_banner_text_presets": [{"badge": "正品保障", "line1": "护膝福利", "line2": "买二送一"}],
            },
        )
        assert p_res.status_code == 201, p_res.text
        p_data = p_res.json()
        prod_id = p_data["id"]
        assert p_data["compliance_png_status"] == "pending_review"
        assert p_data["break_even_roi"] == 1.9  # inherited locked ROI from master

        # Admin approves operator-submitted bottom compliance PNG
        ap_res = await client.post(
            f"/api/v1/products/{prod_id}/approve-compliance-png",
            headers=admin_h,
            json={"approve": True, "note": "合规通过"},
        )
        assert ap_res.status_code == 200 and ap_res.json()["compliance_png_status"] == "approved"

        # Top banners immediately readable without approval
        tb_lib = await client.get(f"/api/v1/products/top-banners?product_name=主档护膝贴_{uid}", headers=op1_h)
        assert tb_lib.status_code == 200 and len(tb_lib.json()) >= 1

        # 4. Taboos: company vs product scope + manual collision word tag
        t1 = await client.post(
            "/api/v1/taboos",
            headers=op1_h,
            json={
                "scope": "company",
                "product_name": "通用",
                "taboo_phrase": f"绝对第一_{uid}",
                "is_collision_word": False,
            },
        )
        assert t1.status_code == 201 and t1.json()["scope"] == "company"
        taboo_ids.append(t1.json()["id"])

        patch_t = await client.patch(
            f"/api/v1/taboos/{t1.json()['id']}",
            headers=op1_h,
            json={"is_collision_word": True},
        )
        assert patch_t.status_code == 200 and patch_t.json()["is_collision_word"] is True

        col_list = await client.get("/api/v1/taboos?collision_only=true", headers=op1_h)
        assert any(x["id"] == t1.json()["id"] for x in col_list.json())
    finally:
        async with AsyncSessionLocal() as db:
            if order_g2_id:
                await db.execute(delete(DispatchAssignment).where(DispatchAssignment.order_id == order_g2_id))
                await db.execute(delete(DispatchOrder).where(DispatchOrder.id == order_g2_id))
            if prod_id:
                await db.execute(delete(OperatorProduct).where(OperatorProduct.id == prod_id))
            if master_id:
                await db.execute(delete(ProductMaster).where(ProductMaster.id == master_id))
            for tid in taboo_ids:
                await db.execute(delete(ComplianceTaboo).where(ComplianceTaboo.id == tid))
            for uid_del in [op2_id, ed_g2_id]:
                if uid_del:
                    await db.execute(delete(Notification).where(Notification.recipient_id == uid_del))
                    await db.execute(delete(User).where(User.id == uid_del))
            await db.commit()


async def test_m25a_review_naming_idle_48h_notifications_downloads_and_20d_cleanup(client: AsyncClient):
    admin_tok = await _login(client, "admin", "admin123")
    op_tok = await _login(client, "operator", "operator123")
    ed1_tok = await _login(client, "editor1", "editor123")
    admin_h = {"Authorization": f"Bearer {admin_tok}"}
    op_h = {"Authorization": f"Bearer {op_tok}"}
    ed1_h = {"Authorization": f"Bearer {ed1_tok}"}
    uid = uuid.uuid4().hex[:6]

    users_res = await client.get("/api/v1/users", headers=op_h)
    ed1_id = next(u["id"] for u in users_res.json() if u["username"] == "editor1")

    order_id = None
    stale_asset_id = None
    dl_req_id = None

    try:
        # Non-AI order with blank video_link is rejected (400)
        bad_order = await client.post(
            "/api/v1/dispatches",
            headers=op_h,
            json={
                "project_name": f"校验测试_{uid}",
                "demand_type": "1:1复刻",
                "video_link": "",
                "editor_ids": [ed1_id],
            },
        )
        assert bad_order.status_code == 400

        # AI待爆开头 allows blank video_link + 5-star urgent triggers editor notification
        ok_order = await client.post(
            "/api/v1/dispatches",
            headers=op_h,
            json={
                "project_name": f"护眼贴_{uid}",
                "material_keyword": "久坐护眼",
                "demand_type": "AI待爆开头",
                "video_link": "",
                "priority_stars": 5,
                "editor_ids": [ed1_id],
            },
        )
        assert ok_order.status_code == 201, ok_order.text
        order_id = ok_order.json()["id"]
        assign_id = ok_order.json()["assignments"][0]["id"]

        # Editor received unread urgent notification
        ed_notifs = await client.get("/api/v1/governance/notifications?unread_only=true", headers=ed1_h)
        assert ed_notifs.status_code == 200
        assert any(n["event_type"] == "urgent_order" and n["related_id"] == order_id for n in ed_notifs.json()["items"])

        # Editor submits output -> new naming format: 分单号-素材关键字-产品名-日期-剪辑名.mp4
        sub = await client.post(
            f"/api/v1/dispatches/{order_id}/assignments/{assign_id}/submit",
            headers=ed1_h,
            json={},
        )
        assert sub.status_code == 200, sub.text
        fname = sub.json()["output_filename"]
        assert fname.startswith(f"{order_id}-久坐护眼-护眼贴_{uid}-") and fname.endswith(".mp4")

        # Simulate 50h idle -> verify is_idle_warning=True, then mark-downloaded clears it
        async with AsyncSessionLocal() as db:
            a_row = (await db.execute(select(DispatchAssignment).where(DispatchAssignment.id == assign_id))).scalar_one()
            a_row.submitted_at = datetime.now(timezone.utc) - timedelta(hours=50)
            await db.commit()

        o_list = await client.get(f"/api/v1/dispatches?project_name=护眼贴_{uid}", headers=op_h)
        target_o = next(o for o in o_list.json() if o["id"] == order_id)
        assert target_o["has_idle_warning"] is True
        assert target_o["assignments"][0]["is_idle_warning"] is True

        dl_mark = await client.post(
            f"/api/v1/dispatches/{order_id}/assignments/{assign_id}/mark-downloaded",
            headers=op_h,
        )
        assert dl_mark.status_code == 200 and dl_mark.json()["is_idle_warning"] is False

        # Rework without review_note must be rejected (400)
        bad_rework = await client.post(
            f"/api/v1/dispatches/{order_id}/assignments/{assign_id}/review",
            headers=op_h,
            json={"review_status": "rework", "review_note": "   "},
        )
        assert bad_rework.status_code == 400

        # Rework with note + screenshot + Phase-2 AI review placeholder + simplified passed/rejected audit
        good_rework = await client.post(
            f"/api/v1/dispatches/{order_id}/assignments/{assign_id}/review",
            headers=op_h,
            json={
                "review_status": "rework",
                "review_note": "第4秒药盒穿帮需重做",
                "review_screenshot_keys": [f"team_1/dispatches/review_frame_{uid}.png"],
                "audit_status": "passed",
            },
        )
        assert good_rework.status_code == 200
        assert len(good_rework.json()["review_screenshot_keys"]) == 1

        ai_rev = await client.post(
            f"/api/v1/dispatches/{order_id}/assignments/{assign_id}/ai-review",
            headers=op_h,
        )
        assert ai_rev.status_code == 200 and ai_rev.json()["ai_review_result"]["mode"] == "phase2_placeholder"

        # 20-day stale asset & batch download approval workflow
        async with AsyncSessionLocal() as db:
            op_user = (await db.execute(select(User).where(User.username == "operator"))).scalar_one()
            stale = Asset(
                team_id=op_user.team_id,
                title=f"过期废片_{uid}",
                asset_type=AssetType.RAW_CLIP.value,
                product_name="护眼贴",
                object_key=f"team_1/raw_clip/stale_{uid}.mp4",
                file_size_bytes=5 * 1024 * 1024,
                usage_count=0,
                created_by=op_user.id,
            )
            db.add(stale)
            await db.flush()
            stale.created_at = datetime.now(timezone.utc) - timedelta(days=25)
            await db.commit()
            stale_asset_id = stale.id

        # Batch download approval: operator requests -> blocked before approval -> admin approves -> executes
        req_res = await client.post(
            "/api/v1/governance/download-approvals",
            headers=op_h,
            json={"asset_ids": [stale_asset_id], "reason": "复盘历史成品"},
        )
        assert req_res.status_code == 201 and req_res.json()["status"] == "pending"
        dl_req_id = req_res.json()["id"]

        exec_blocked = await client.post(f"/api/v1/governance/download-approvals/{dl_req_id}/execute", headers=op_h)
        assert exec_blocked.status_code == 403

        ap_dl = await client.post(
            f"/api/v1/governance/download-approvals/{dl_req_id}/review",
            headers=admin_h,
            json={"approve": True, "review_note": "同意下载"},
        )
        assert ap_dl.status_code == 200 and ap_dl.json()["status"] == "approved"

        exec_ok = await client.post(f"/api/v1/governance/download-approvals/{dl_req_id}/execute", headers=op_h)
        assert exec_ok.status_code == 200 and exec_ok.json()["download_count"] == 1

        # 20-day stale scan + one-click archive
        stale_scan = await client.get("/api/v1/governance/cleanup/stale-assets?days=20", headers=admin_h)
        assert stale_scan.status_code == 200
        assert any(i["id"] == stale_asset_id for i in stale_scan.json()["items"])

        arch = await client.post(
            "/api/v1/governance/cleanup/archive",
            headers=admin_h,
            json={"asset_ids": [stale_asset_id], "purge_storage": False},
        )
        assert arch.status_code == 200 and arch.json()["archived_count"] == 1
    finally:
        async with AsyncSessionLocal() as db:
            if order_id:
                await db.execute(delete(Notification).where(Notification.related_id == order_id))
                await db.execute(delete(DispatchAssignment).where(DispatchAssignment.order_id == order_id))
                await db.execute(delete(DispatchOrder).where(DispatchOrder.id == order_id))
            if dl_req_id:
                await db.execute(delete(Notification).where(Notification.related_id == dl_req_id))
                await db.execute(delete(DownloadApprovalRequest).where(DownloadApprovalRequest.id == dl_req_id))
            if stale_asset_id:
                await db.execute(delete(Asset).where(Asset.id == stale_asset_id))
            await db.commit()
