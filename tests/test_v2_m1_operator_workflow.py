from pathlib import Path
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from app.core.database import AsyncSessionLocal
from app.core.security import hash_password
from app.core.storage import storage
from app.main import app
from app.models.asset import Asset
from app.models.auth import User, UserRole
from app.models.workflow_v2 import (
    ComplianceTaboo,
    DispatchAssignment,
    DispatchOrder,
    OperatorProduct,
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


async def test_v2_m1_private_product_isolation_and_taboo_dedup(client: AsyncClient):
    op1_tok = await _login(client, "operator", "operator123")
    ed_tok = await _login(client, "editor1", "editor123")
    uid = uuid.uuid4().hex[:6]

    # Create temporary second operator to strictly verify private product isolation
    op2_username = f"op_iso_{uid}"
    async with AsyncSessionLocal() as db:
        op1 = (await db.execute(select(User).where(User.username == "operator"))).scalar_one()
        op2 = User(
            team_id=op1.team_id,
            username=op2_username,
            display_name="测试运营2",
            password_hash=hash_password("op2pass123"),
            role=UserRole.OPERATOR.value,
            is_active=True,
        )
        db.add(op2)
        await db.commit()
        op2_id = op2.id

    prod_id = None
    taboo_id = None
    try:
        op2_tok = await _login(client, op2_username, "op2pass123")

        # 1. Operator 1 creates a private product
        cr = await client.post(
            "/api/v1/products",
            headers={"Authorization": f"Bearer {op1_tok}"},
            json={
                "name": f"冰冰瘦私有测试_{uid}",
                "primary_symptom": "肥胖",
                "appearance_desc": "上白下蓝长方盒，正面有女性腰腹线条图",
                "usage_desc": "每天1贴，睡前贴敷6小时",
                "efficacy_desc": "辅助体重管理日常护理",
                "break_even_roi": 1.8,
                "top_banner_text_presets": [{"badge": "正品保障", "line1": "冰冰瘦福利大促", "line2": "拍一发三"}],
            },
        )
        assert cr.status_code == 201, cr.text
        prod_id = cr.json()["id"]

        # 2. Operator 2 CANNOT see or edit Operator 1's private product
        l2 = await client.get("/api/v1/products", headers={"Authorization": f"Bearer {op2_tok}"})
        assert l2.status_code == 200
        assert all(p["id"] != prod_id for p in l2.json())

        p2 = await client.patch(
            f"/api/v1/products/{prod_id}",
            headers={"Authorization": f"Bearer {op2_tok}"},
            json={"name": "试图篡改"},
        )
        assert p2.status_code == 403

        # 3. Editor gets 403 on private product library
        ed_res = await client.get("/api/v1/products", headers={"Authorization": f"Bearer {ed_tok}"})
        assert ed_res.status_code == 403

        # 4. Shared compliance taboo auto-deduplication
        t1 = await client.post(
            "/api/v1/taboos",
            headers={"Authorization": f"Bearer {op1_tok}"},
            json={"product_name": f"冰冰瘦私有测试_{uid}", "taboo_phrase": f"绝对瘦十斤_{uid}", "safe_replacement": "辅助体重管理"},
        )
        assert t1.status_code == 201 and t1.json()["deduplicated"] is False
        taboo_id = t1.json()["id"]

        t2 = await client.post(
            "/api/v1/taboos",
            headers={"Authorization": f"Bearer {op2_tok}"},
            json={"product_name": f"冰冰瘦私有测试_{uid}", "taboo_phrase": f"绝对瘦十斤_{uid}"},
        )
        assert t2.status_code == 201 and t2.json()["deduplicated"] is True and t2.json()["hit_count"] == 2
    finally:
        async with AsyncSessionLocal() as db:
            if prod_id:
                await db.execute(delete(OperatorProduct).where(OperatorProduct.id == prod_id))
            if taboo_id:
                await db.execute(delete(ComplianceTaboo).where(ComplianceTaboo.id == taboo_id))
            await db.execute(delete(User).where(User.id == op2_id))
            await db.commit()


async def test_v2_m1_reverse_adapt_dispatch_multi_editor_and_audit_harvest(client: AsyncClient):
    op_tok = await _login(client, "operator", "operator123")
    ed1_tok = await _login(client, "editor1", "editor123")
    ed3_tok = await _login(client, "editor3", "editor123")
    op_h = {"Authorization": f"Bearer {op_tok}"}
    uid = uuid.uuid4().hex[:6]
    prod_name = f"冰冰瘦联调_{uid}"

    # Lookup editor1 & editor2 IDs
    users_res = await client.get("/api/v1/users", headers=op_h)
    assert users_res.status_code == 200
    users_by_name = {u["username"]: u["id"] for u in users_res.json()}
    ed1_id, ed2_id = users_by_name["editor1"], users_by_name["editor2"]

    # Upload real sample MP4
    real_mp4 = Path(r"D:\AGY_Work\inputs\飞书20261204-165838.mp4")
    obj_key = f"team_1/external_viral/m1_rev_{uid}.mp4"
    storage.upload_file(str(real_mp4), obj_key, content_type="video/mp4")
    a_res = await client.post(
        "/api/v1/assets",
        headers=op_h,
        json={"title": f"爆款样本_{uid}", "asset_type": "external_viral", "product_name": prod_name, "object_key": obj_key},
    )
    assert a_res.status_code == 201
    src_asset_id = a_res.json()["id"]

    p_res = await client.post(
        "/api/v1/products",
        headers=op_h,
        json={
            "name": prod_name,
            "primary_symptom": "肥胖",
            "appearance_desc": "上白下蓝长方盒",
            "usage_desc": "每天1贴",
            "efficacy_desc": "日常舒适护理",
            "packaging_noun": "贴盒",
            "unit_noun": "磁疗贴",
        },
    )
    assert p_res.status_code == 201
    prod_id = p_res.json()["id"]
    order_id = None

    try:
        # 1. 15s trim + NovaTV-style reverse prompt
        rev = await client.post(
            "/api/v1/dispatches/reverse-prompt",
            headers=op_h,
            json={"source_asset_id": src_asset_id, "start_sec": 0, "end_sec": 12, "packaging_noun": "药盒", "unit_noun": "胶囊"},
        )
        assert rev.status_code == 200, rev.text
        rev_data = rev.json()
        assert "全程不要字幕" in rev_data["prompt"]
        assert "穿帮" in rev_data["prompt"] or "走形" in rev_data["prompt"]
        assert rev_data["trimmed_preview_url"]

        # 2. Adapt by operator private product -> 3 differentiated prompts
        adp = await client.post(
            "/api/v1/dispatches/adapt-prompts",
            headers=op_h,
            json={"base_prompt": rev_data["prompt"], "product_id": prod_id, "count": 3},
        )
        assert adp.status_code == 200, adp.text
        variants = adp.json()["variants"]
        assert len(variants) == 3
        assert all(prod_name in v["prompt"] and "全程不要字幕" in v["prompt"] for v in variants)

        # 3. Create 1:1 Feishu Dispatch Order assigning editor1 & editor2
        disp = await client.post(
            "/api/v1/dispatches",
            headers=op_h,
            json={
                "product_id": prod_id,
                "project_name": prod_name,
                "video_link": f"12-6-{uid}",
                "demand_type": "AI待爆开头",
                "primary_symptom": "肥胖",
                "script_text": variants[0]["prompt"],
                "remark": "注意不要穿帮",
                "priority_stars": 5,
                "editor_ids": [ed1_id, ed2_id],
            },
        )
        assert disp.status_code == 201, disp.text
        order = disp.json()
        order_id = order["id"]
        assert len(order["assignments"]) == 2
        assert all(a["progress_status"] == "" for a in order["assignments"])

        # 4. Editor1 sees assigned order; Editor3 does NOT see it
        e1_list = await client.get("/api/v1/dispatches", headers={"Authorization": f"Bearer {ed1_tok}"})
        assert any(o["id"] == order_id for o in e1_list.json())
        e3_list = await client.get("/api/v1/dispatches", headers={"Authorization": f"Bearer {ed3_tok}"})
        assert all(o["id"] != order_id for o in e3_list.json())

        # 5. Editor1 submits output -> progress auto-flips to 'completed' with standardized filename
        ed1_assign = next(a for a in order["assignments"] if a["editor_id"] == ed1_id)
        sub = await client.post(
            f"/api/v1/dispatches/{order_id}/assignments/{ed1_assign['id']}/submit",
            headers={"Authorization": f"Bearer {ed1_tok}"},
            json={"output_asset_id": src_asset_id},
        )
        assert sub.status_code == 200, sub.text
        sub_data = sub.json()
        assert sub_data["progress_status"] == "completed"
        assert prod_name in sub_data["output_filename"] and sub_data["output_filename"].endswith(".mp4")

        # 6. Operator reviews & backfills reject reason -> auto-harvests deduplicated taboos
        r_rev = await client.post(
            f"/api/v1/dispatches/{order_id}/assignments/{ed1_assign['id']}/review",
            headers=op_h,
            json={
                "review_status": "approved",
                "audit_status": "rejected",
                "audit_reject_reason": f"代谢不能提_{uid}；年份不能提_{uid}",
            },
        )
        assert r_rev.status_code == 200, r_rev.text
        assert len(r_rev.json()["harvested_taboos"]) == 2

        tb_list = await client.get(f"/api/v1/taboos?product_name={prod_name}", headers=op_h)
        phrases = [t["taboo_phrase"] for t in tb_list.json()]
        assert f"代谢不能提_{uid}" in phrases and f"年份不能提_{uid}" in phrases

        # 7. Ads 4-alert summary endpoint works cleanly
        al = await client.get("/api/v1/ads/alerts-summary", headers=op_h)
        assert al.status_code == 200, al.text
        al_data = al.json()
        assert "roi_below_count" in al_data and "p0_subject_count" in al_data and "hot_over_3000_count" in al_data
    finally:
        async with AsyncSessionLocal() as db:
            if order_id:
                await db.execute(delete(DispatchAssignment).where(DispatchAssignment.order_id == order_id))
                await db.execute(delete(DispatchOrder).where(DispatchOrder.id == order_id))
            await db.execute(delete(ComplianceTaboo).where(ComplianceTaboo.product_name == prod_name))
            await db.execute(delete(OperatorProduct).where(OperatorProduct.id == prod_id))
            await db.execute(delete(Asset).where(Asset.id == src_asset_id))
            await db.commit()
