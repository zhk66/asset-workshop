from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import get_current_user, require_roles
from app.core.storage import storage
from app.models.asset import Asset, AssetType
from app.models.auth import User, UserRole
from app.models.workflow_v2 import DownloadApprovalRequest, Notification
from app.services.notifications import create_and_push_notification, get_team_admin_ids

router = APIRouter(prefix="/governance", tags=["governance-and-notifications"])


class DownloadApprovalCreateRequest(BaseModel):
    asset_ids: list[int] = Field(min_length=1, max_length=100)
    reason: str = Field(default="批量下载历史成品/爆款素材", max_length=500)


class DownloadApprovalReviewRequest(BaseModel):
    approve: bool = True
    review_note: str | None = Field(default=None, max_length=500)


class CleanupArchiveRequest(BaseModel):
    asset_ids: list[int] = Field(min_length=1, max_length=200)
    purge_storage: bool = False


# ---------------------------------------------------------------------------
# Dual-channel Notification Center (in-app unread red badge + Feishu status)
# ---------------------------------------------------------------------------
@router.get("/notifications")
async def list_my_notifications(
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    unread_res = await db.execute(
        select(func.count(Notification.id)).where(
            Notification.team_id == current_user.team_id,
            Notification.recipient_id == current_user.id,
            Notification.is_read.is_(False),
        )
    )
    unread_count = int(unread_res.scalar() or 0)

    stmt = select(Notification).where(
        Notification.team_id == current_user.team_id,
        Notification.recipient_id == current_user.id,
    )
    if unread_only:
        stmt = stmt.where(Notification.is_read.is_(False))
    res = await db.execute(stmt.order_by(Notification.id.desc()).limit(limit))
    items = [
        {
            "id": n.id,
            "event_type": n.event_type,
            "title": n.title,
            "content": n.content,
            "related_type": n.related_type,
            "related_id": n.related_id,
            "is_read": n.is_read,
            "feishu_sent": n.feishu_sent,
            "feishu_error": n.feishu_error,
            "created_at": n.created_at,
        }
        for n in res.scalars().all()
    ]
    return {"unread_count": unread_count, "items": items}


@router.post("/notifications/{notif_id}/read")
async def mark_notification_read(
    notif_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(Notification).where(
            Notification.id == notif_id,
            Notification.recipient_id == current_user.id,
        )
    )
    n = res.scalar_one_or_none()
    if n is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="通知不存在")
    n.is_read = True
    await db.commit()
    return {"id": n.id, "is_read": True}


@router.post("/notifications/read-all")
async def mark_all_notifications_read(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(Notification).where(
            Notification.team_id == current_user.team_id,
            Notification.recipient_id == current_user.id,
            Notification.is_read.is_(False),
        )
    )
    rows = list(res.scalars().all())
    for r in rows:
        r.is_read = True
    await db.commit()
    return {"marked_count": len(rows)}


# ---------------------------------------------------------------------------
# Historical Asset Batch Download Audit Log + Admin Approval
# ---------------------------------------------------------------------------
def _serialize_dl_req(r: DownloadApprovalRequest) -> dict:
    return {
        "id": r.id,
        "requester_id": r.requester_id,
        "requester_name": r.requester_name,
        "asset_ids": r.asset_ids or [],
        "asset_count": len(r.asset_ids or []),
        "reason": r.reason,
        "status": r.status,
        "reviewer_id": r.reviewer_id,
        "review_note": r.review_note,
        "reviewed_at": r.reviewed_at,
        "download_count": r.download_count,
        "created_at": r.created_at,
    }


@router.get("/download-approvals")
async def list_download_approvals(
    status_filter: str | None = Query(default=None, alias="status"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    stmt = select(DownloadApprovalRequest).where(DownloadApprovalRequest.team_id == current_user.team_id)
    if current_user.role != UserRole.ADMIN.value:
        stmt = stmt.where(DownloadApprovalRequest.requester_id == current_user.id)
    if status_filter:
        stmt = stmt.where(DownloadApprovalRequest.status == status_filter)
    res = await db.execute(stmt.order_by(DownloadApprovalRequest.id.desc()).limit(100))
    return [_serialize_dl_req(r) for r in res.scalars().all()]


@router.post("/download-approvals", status_code=status.HTTP_201_CREATED)
async def create_download_approval_request(
    payload: DownloadApprovalCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    unique_ids = list(dict.fromkeys(payload.asset_ids))
    a_res = await db.execute(
        select(Asset.id).where(Asset.team_id == current_user.team_id, Asset.id.in_(unique_ids))
    )
    valid_ids = [r[0] for r in a_res.all()]
    if not valid_ids:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到可下载的有效素材")

    is_admin = current_user.role == UserRole.ADMIN.value
    req = DownloadApprovalRequest(
        team_id=current_user.team_id,
        requester_id=current_user.id,
        requester_name=current_user.display_name or current_user.username,
        asset_ids=valid_ids,
        reason=payload.reason.strip() or "批量下载历史成品",
        status="approved" if is_admin else "pending",
        reviewer_id=current_user.id if is_admin else None,
        reviewed_at=datetime.now(timezone.utc) if is_admin else None,
    )
    db.add(req)
    await db.flush()

    if not is_admin:
        admin_ids = await get_team_admin_ids(db, current_user.team_id)
        await create_and_push_notification(
            db=db,
            team_id=current_user.team_id,
            recipient_ids=admin_ids,
            event_type="download_approval",
            title=f"批量下载审批申请（{len(valid_ids)} 条素材）",
            content=f"{req.requester_name} 申请批量下载 {len(valid_ids)} 条历史成品/爆款素材，原因：{req.reason}",
            related_type="download_approval",
            related_id=req.id,
        )

    await db.commit()
    await db.refresh(req)
    return _serialize_dl_req(req)


@router.post("/download-approvals/{req_id}/review")
async def review_download_approval(
    req_id: int,
    payload: DownloadApprovalReviewRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(DownloadApprovalRequest).where(
            DownloadApprovalRequest.id == req_id,
            DownloadApprovalRequest.team_id == current_user.team_id,
        )
    )
    req = res.scalar_one_or_none()
    if req is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="下载审批单不存在")

    req.status = "approved" if payload.approve else "rejected"
    req.reviewer_id = current_user.id
    req.review_note = (payload.review_note or "").strip() or None
    req.reviewed_at = datetime.now(timezone.utc)

    await create_and_push_notification(
        db=db,
        team_id=current_user.team_id,
        recipient_ids=[req.requester_id],
        event_type="download_approval",
        title=f"批量下载申请已{'批准' if payload.approve else '驳回'}（#{req.id}）",
        content=req.review_note or ("主管已批准，可前往执行下载" if payload.approve else "主管已驳回此次批量下载申请"),
        related_type="download_approval",
        related_id=req.id,
    )
    await db.commit()
    await db.refresh(req)
    return _serialize_dl_req(req)


@router.post("/download-approvals/{req_id}/execute")
async def execute_approved_batch_download(
    req_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(DownloadApprovalRequest).where(
            DownloadApprovalRequest.id == req_id,
            DownloadApprovalRequest.team_id == current_user.team_id,
        )
    )
    req = res.scalar_one_or_none()
    if req is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="下载审批单不存在")
    if current_user.role != UserRole.ADMIN.value and req.requester_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权执行他人的下载审批单")
    if req.status != "approved":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="该批量下载申请尚未获主管批阅通过")

    a_res = await db.execute(
        select(Asset).where(Asset.team_id == current_user.team_id, Asset.id.in_(req.asset_ids or []))
    )
    files = [
        {
            "asset_id": a.id,
            "title": a.title,
            "product_name": a.product_name,
            "download_url": storage.generate_preview_url(a.object_key),
        }
        for a in a_res.scalars().all()
    ]
    req.download_count += 1
    await db.commit()
    return {"approval_id": req.id, "download_count": req.download_count, "files": files}


# ---------------------------------------------------------------------------
# 20-Day Stale Intermediate/Waste Asset Cleanup Reminder & Admin One-Click Archive
# ---------------------------------------------------------------------------
@router.get("/cleanup/stale-assets")
async def list_stale_assets_for_cleanup(
    days: int | None = Query(default=None, ge=0, le=365),
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """List raw/intermediate/waste clips older than retention days (default 20 days) for Admin one-click cleanup."""
    retention_days = get_settings().cleanup_retention_days if days is None else days
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    res = await db.execute(
        select(Asset)
        .where(
            Asset.team_id == current_user.team_id,
            Asset.status != "archived",
            Asset.asset_type.in_([AssetType.RAW_CLIP.value, AssetType.FINISHED.value]),
            Asset.usage_count == 0,
            Asset.created_at <= cutoff,
        )
        .order_by(Asset.created_at.asc())
        .limit(200)
    )
    rows = list(res.scalars().all())
    total_bytes = sum(int(a.file_size_bytes or 0) for a in rows)
    return {
        "retention_days": retention_days,
        "cutoff_at": cutoff,
        "stale_count": len(rows),
        "reclaimable_mb": round(total_bytes / (1024 * 1024), 2),
        "items": [
            {
                "id": a.id,
                "title": a.title,
                "asset_type": a.asset_type,
                "product_name": a.product_name,
                "file_size_bytes": a.file_size_bytes,
                "usage_count": a.usage_count,
                "created_at": a.created_at,
                "object_key": a.object_key,
            }
            for a in rows
        ],
    }


@router.post("/cleanup/archive")
async def archive_stale_assets(
    payload: CleanupArchiveRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(Asset).where(
            Asset.team_id == current_user.team_id,
            Asset.id.in_(payload.asset_ids),
            Asset.status != "archived",
        )
    )
    rows = list(res.scalars().all())
    reclaimed_bytes = 0
    archived_ids: list[int] = []
    for a in rows:
        a.status = "archived"
        reclaimed_bytes += int(a.file_size_bytes or 0)
        archived_ids.append(a.id)
        if payload.purge_storage and a.object_key:
            try:
                storage.delete_object(a.object_key)
            except Exception:
                pass
    await db.commit()
    return {
        "archived_count": len(archived_ids),
        "archived_ids": archived_ids,
        "reclaimed_mb": round(reclaimed_bytes / (1024 * 1024), 2),
    }
