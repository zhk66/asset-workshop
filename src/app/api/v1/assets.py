from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
import hashlib
import subprocess
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import get_current_user, require_roles
from app.core.storage import storage
from app.models.asset import Asset, AssetAnalysis, BgmTrack
from app.models.auth import User, UserRole
from app.models.production import RenderJob, Script
from app.models.task import AssetClaim, Task
from app.schemas.api import (
    AssetCreateRequest,
    AssetOut,
    PaginatedAssets,
    UploadUrlRequest,
    UploadUrlResponse,
)

router = APIRouter(prefix="/assets", tags=["assets"])


@router.post("/upload-url", response_model=UploadUrlResponse)
async def request_upload_url(
    payload: UploadUrlRequest,
    current_user: User = Depends(get_current_user),
) -> UploadUrlResponse:
    ext = PurePosixPath(payload.filename).suffix.lower() or ".mp4"
    object_key = f"team_{current_user.team_id}/{payload.asset_type}/{uuid.uuid4().hex}{ext}"
    url = storage.generate_upload_url(object_key=object_key, content_type=payload.content_type)
    preview_url = storage.generate_preview_url(object_key=object_key)
    return UploadUrlResponse(object_key=object_key, upload_url=url, preview_url=preview_url)


def _probe_duration_from_object_key(object_key: str) -> float | None:
    """Fast ffprobe duration check via internal presigned URL so uploaded videos never show '?s'."""
    if not storage.object_exists(object_key):
        return None
    settings = get_settings()
    try:
        url = storage.generate_preview_url(object_key, expires_in=120)
        pr = subprocess.run(
            [
                settings.ffprobe_bin,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                url,
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if pr.returncode == 0 and pr.stdout.strip():
            val = float(pr.stdout.strip())
            if val > 0:
                return round(val, 1)
    except Exception:
        return None
    return None


@router.post("", response_model=AssetOut, status_code=status.HTTP_201_CREATED)
async def create_asset(
    payload: AssetCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AssetOut:
    expected_prefix = f"team_{current_user.team_id}/"
    if not payload.object_key.startswith(expected_prefix) or ".." in payload.object_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="非法的对象存储路径（必须属于当前团队目录）",
        )

    # Inherit product_name from parent_asset_id automatically if caller omitted it
    product_name = (payload.product_name or "").strip() or None
    if not product_name and isinstance(payload.tags, dict) and payload.tags.get("parent_asset_id"):
        try:
            parent = await db.get(Asset, int(payload.tags["parent_asset_id"]))
            if parent and parent.team_id == current_user.team_id and parent.product_name:
                product_name = parent.product_name
        except (TypeError, ValueError):
            pass

    # Auto-detect real video duration via ffprobe so remix dropdowns never show '?s'
    duration_sec = payload.duration_sec
    if duration_sec is None:
        duration_sec = _probe_duration_from_object_key(payload.object_key)

    asset = Asset(
        team_id=current_user.team_id,
        title=payload.title,
        asset_type=payload.asset_type,
        category=payload.category,
        product_name=product_name,
        slot_hint=payload.slot_hint,
        object_key=payload.object_key,
        file_md5=payload.file_md5,
        file_size_bytes=payload.file_size_bytes,
        duration_sec=duration_sec,
        rights_verified=payload.rights_verified,
        max_concurrent_claims=payload.max_concurrent_claims,
        tags=payload.tags,
        created_by=current_user.id,
    )
    db.add(asset)
    await db.commit()
    await db.refresh(asset)
    out = AssetOut.model_validate(asset)
    out.active_claims = 0
    return out


@router.get("", response_model=PaginatedAssets)
async def list_assets(
    asset_type: str | None = None,
    category: str | None = None,
    product_name: str | None = None,
    slot_hint: str | None = None,
    keyword: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PaginatedAssets:
    filters = [Asset.team_id == current_user.team_id]
    if asset_type:
        filters.append(Asset.asset_type == asset_type)
    if category:
        filters.append(Asset.category == category)
    if product_name:
        filters.append(Asset.product_name == product_name)
    if slot_hint:
        filters.append(Asset.slot_hint == slot_hint)
    if keyword:
        filters.append(Asset.title.ilike(f"%{keyword}%"))

    total_res = await db.execute(select(func.count()).select_from(Asset).where(*filters))
    total = int(total_res.scalar_one())

    stmt = (
        select(Asset)
        .where(*filters)
        .order_by(Asset.created_at.desc(), Asset.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    assets = (await db.execute(stmt)).scalars().all()

    # Batch load active claim counts (avoids N+1 queries)
    asset_ids = [a.id for a in assets]
    claim_counts: dict[int, int] = {}
    if asset_ids:
        c_res = await db.execute(
            select(AssetClaim.asset_id, func.count(AssetClaim.id))
            .where(AssetClaim.asset_id.in_(asset_ids), AssetClaim.status == "active")
            .group_by(AssetClaim.asset_id)
        )
        claim_counts = {row[0]: int(row[1]) for row in c_res.all()}

    items = []
    for a in assets:
        out = AssetOut.model_validate(a)
        out.active_claims = claim_counts.get(a.id, 0)
        items.append(out)

    return PaginatedAssets(total=total, page=page, page_size=page_size, items=items)


def _nas_search_roots() -> list[Path]:
    """Return existing NAS / local-synced product clip roots (Linux /mnt/nas/shuangxin-2 or Windows D:\\AGY_Work)."""
    candidates = [
        Path("/mnt/nas/shuangxin-2"),
        Path(r"\\192.168.110.251\双新-2"),
        Path(r"D:\AGY_Work\nas_clips"),
        Path(r"D:\AGY_Work\inputs"),
    ]
    return [p for p in candidates if p.exists() and p.is_dir()]


@router.get("/products")
async def list_distinct_products(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[str]:
    """List distinct non-empty product names in the current team's asset pool for strict same-product remixing."""
    res = await db.execute(
        select(Asset.product_name)
        .where(
            Asset.team_id == current_user.team_id,
            Asset.product_name.is_not(None),
            Asset.product_name != "",
        )
        .distinct()
        .order_by(Asset.product_name.asc())
    )
    return [r[0].strip() for r in res.all() if r[0] and r[0].strip()]


@router.get("/nas-product-clips")
async def scan_nas_same_product_clips(
    product_name: str = Query(default=""),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Scan mounted NAS (双新-2) or local synced folder for same-product candidate MP4 clips."""
    _ = current_user
    roots = _nas_search_roots()
    prod = product_name.strip()
    matched: list[dict] = []
    all_clips: list[dict] = []
    video_exts = {".mp4", ".mov", ".mkv"}

    for root in roots:
        try:
            for p in root.rglob("*"):
                if not p.is_file() or p.suffix.lower() not in video_exts:
                    continue
                rel = str(p.relative_to(root))
                item = {
                    "root": str(root),
                    "file_path": str(p),
                    "relative_path": rel,
                    "filename": p.name,
                    "size_mb": round(p.stat().st_size / (1024 * 1024), 2),
                    "matched_product": bool(prod and prod.lower() in str(p).lower()),
                }
                all_clips.append(item)
                if item["matched_product"]:
                    matched.append(item)
                if len(all_clips) >= 80:
                    break
        except OSError:
            continue

    return {
        "product_name": prod,
        "scanned_roots": [str(r) for r in roots],
        "matched_count": len(matched),
        "items": matched if matched else all_clips[:30],
        "fallback_to_all": len(matched) == 0 and len(all_clips) > 0,
    }


class NasImportClipRequest(BaseModel):
    file_path: str
    product_name: str = Field(min_length=1, max_length=120)
    slot_hint: str | None = None
    title: str | None = None


@router.post("/nas-import-clip", response_model=AssetOut, status_code=status.HTTP_201_CREATED)
async def import_nas_clip_to_pool(
    payload: NasImportClipRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AssetOut:
    """Import a scanned NAS same-product clip into MinIO & Asset table for immediate remixing."""
    target = Path(payload.file_path).resolve()
    allowed_roots = [r.resolve() for r in _nas_search_roots()]
    if not any(target == r or r in target.parents for r in allowed_roots):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="仅允许导入已授权 NAS / 素材目录下的视频文件")
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="指定的 NAS 视频文件不存在")

    data = target.read_bytes()
    file_md5 = hashlib.md5(data).hexdigest()

    # Probe actual duration via ffprobe
    settings = get_settings()
    dur_sec: float | None = None
    try:
        pr = subprocess.run(
            [
                settings.ffprobe_bin,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(target),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if pr.returncode == 0 and pr.stdout.strip():
            dur_sec = round(float(pr.stdout.strip()), 1)
    except Exception:
        dur_sec = None

    ext = target.suffix.lower() or ".mp4"
    obj_key = f"team_{current_user.team_id}/raw_clip/nas_{uuid.uuid4().hex[:10]}{ext}"
    storage.put_bytes(obj_key, data, content_type="video/mp4")

    asset = Asset(
        team_id=current_user.team_id,
        title=(payload.title or target.stem).strip(),
        asset_type="raw_clip",
        category="大健康",
        product_name=payload.product_name.strip(),
        slot_hint=payload.slot_hint,
        object_key=obj_key,
        file_md5=file_md5,
        file_size_bytes=len(data),
        duration_sec=dur_sec,
        rights_verified=True,
        tags={"source": "nas_import", "nas_path": str(target)},
        created_by=current_user.id,
    )
    db.add(asset)
    await db.commit()
    await db.refresh(asset)
    out = AssetOut.model_validate(asset)
    out.active_claims = 0
    return out


async def _hard_delete_asset(db: AsyncSession, asset: Asset) -> None:
    """Safely detach references and delete an asset record."""
    await db.execute(delete(AssetAnalysis).where(AssetAnalysis.asset_id == asset.id))
    await db.execute(delete(AssetClaim).where(AssetClaim.asset_id == asset.id))
    await db.execute(update(RenderJob).where(RenderJob.output_asset_id == asset.id).values(output_asset_id=None))
    await db.execute(update(Script).where(Script.source_asset_id == asset.id).values(source_asset_id=None))
    await db.execute(update(Task).where(Task.output_asset_id == asset.id).values(output_asset_id=None))
    task_ids_res = await db.execute(select(Task.id).where(Task.asset_id == asset.id))
    tids = [r[0] for r in task_ids_res.all()]
    if tids:
        await db.execute(delete(AssetClaim).where(AssetClaim.task_id.in_(tids)))
        await db.execute(delete(Task).where(Task.id.in_(tids)))
    await db.delete(asset)
    await db.commit()


@router.get("/delete-requests")
async def list_delete_requests(
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Admin-only inbox of pending asset deletion requests submitted by operators/editors."""
    res = await db.execute(
        select(Asset)
        .where(Asset.team_id == current_user.team_id, Asset.status == "pending_delete")
        .order_by(Asset.updated_at.desc(), Asset.id.desc())
    )
    items = []
    for a in res.scalars().all():
        req = (a.tags or {}).get("delete_request") or {}
        items.append(
            {
                "asset_id": a.id,
                "title": a.title,
                "product_name": a.product_name,
                "asset_type": a.asset_type,
                "requested_by": req.get("requested_by"),
                "requester_name": req.get("requester_name") or "团队成员",
                "requester_role": req.get("requester_role") or "editor",
                "reason": req.get("reason") or "申请删除无用/重复素材",
                "requested_at": req.get("requested_at") or a.updated_at.isoformat(),
            }
        )
    return items


@router.delete("/{asset_id}")
async def delete_or_request_delete_asset(
    asset_id: int,
    reason: str = Query(default=""),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Company hierarchy deletion policy (运营主管 -> 运营 & 剪辑; 运营 -> 剪辑):
    - 运营主管 (admin): deletes immediately.
    - 投放运营 (operator) / 剪辑 (editor): submits a deletion approval request message to 运营主管!
    """
    res = await db.execute(
        select(Asset).where(Asset.id == asset_id, Asset.team_id == current_user.team_id)
    )
    asset = res.scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="素材不存在")

    if current_user.role == UserRole.ADMIN.value:
        await _hard_delete_asset(db, asset)
        return {"action": "deleted", "asset_id": asset_id, "message": "素材已直接删除"}

    role_cn = "投放运营" if current_user.role == UserRole.OPERATOR.value else "剪辑师"
    tags = dict(asset.tags or {})
    tags["delete_request"] = {
        "requested_by": current_user.id,
        "requester_name": current_user.display_name,
        "requester_role": role_cn,
        "reason": reason.strip() or "申请清理不需要或重复的素材",
        "requested_at": datetime.now(timezone.utc).isoformat(),
    }
    asset.tags = tags
    asset.status = "pending_delete"
    await db.commit()
    return {
        "action": "approval_requested",
        "asset_id": asset_id,
        "message": "已向运营主管发送删除申请消息，待主管审批通过后自动删除",
    }


@router.post("/{asset_id}/approve-delete")
async def approve_or_reject_asset_delete(
    asset_id: int,
    approve: bool = Query(default=True),
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Admin approves (hard-deletes) or rejects (restores to ready) a pending asset delete request."""
    res = await db.execute(
        select(Asset).where(Asset.id == asset_id, Asset.team_id == current_user.team_id)
    )
    asset = res.scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="素材不存在")

    if approve:
        await _hard_delete_asset(db, asset)
        return {"action": "approved_and_deleted", "asset_id": asset_id, "message": "已批准并删除该素材"}

    tags = dict(asset.tags or {})
    tags.pop("delete_request", None)
    asset.tags = tags
    asset.status = "ready"
    await db.commit()
    return {"action": "rejected", "asset_id": asset_id, "message": "已驳回删除申请，素材已恢复正常"}


@router.get("/{asset_id}/bgms")
async def list_asset_associated_bgms(
    asset_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Return all BGM / separated audio tracks associated with this specific video asset (for expandable row UI)."""
    res = await db.execute(
        select(Asset).where(Asset.id == asset_id, Asset.team_id == current_user.team_id)
    )
    asset = res.scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="素材不存在")

    parent_id = (asset.tags or {}).get("parent_asset_id")
    conds = [
        BgmTrack.object_key.ilike(f"%asset_{asset.id}_%"),
        BgmTrack.mood.ilike(f"%asset:{asset.id}%"),
        BgmTrack.title.ilike(f"{asset.title}%"),
    ]
    if parent_id:
        conds.append(BgmTrack.object_key.ilike(f"%asset_{parent_id}_%"))
        conds.append(BgmTrack.mood.ilike(f"%asset:{parent_id}%"))

    b_res = await db.execute(
        select(BgmTrack)
        .where(BgmTrack.team_id == current_user.team_id, or_(*conds))
        .order_by(BgmTrack.id.desc())
        .limit(20)
    )
    tracks = b_res.scalars().all()
    items = []
    for t in tracks:
        ext = ".mp3" if t.object_key.lower().endswith(".mp3") else ".wav"
        items.append(
            {
                "id": t.id,
                "title": t.title,
                "video_type": t.video_type,
                "mood": t.mood,
                "duration_sec": t.duration_sec,
                "preview_url": storage.generate_preview_url(t.object_key, expires_in=3600),
                "download_url": storage.generate_preview_url(
                    t.object_key, expires_in=3600, download_filename=f"{t.title}{ext}"
                ),
            }
        )
    return items


@router.get("/{asset_id}/preview-url")
async def get_preview_url(
    asset_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(Asset).where(Asset.id == asset_id, Asset.team_id == current_user.team_id)
    )
    asset = res.scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="素材不存在")

    url = storage.generate_preview_url(asset.object_key, expires_in=3600)
    return {"asset_id": asset.id, "preview_url": url, "expires_in": 3600}
