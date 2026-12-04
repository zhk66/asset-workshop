from pathlib import PurePosixPath
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.core.storage import storage
from app.models.asset import Asset
from app.models.auth import User
from app.models.task import AssetClaim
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
    return UploadUrlResponse(object_key=object_key, upload_url=url)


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
    asset = Asset(
        team_id=current_user.team_id,
        title=payload.title,
        asset_type=payload.asset_type,
        category=payload.category,
        product_name=payload.product_name,
        slot_hint=payload.slot_hint,
        object_key=payload.object_key,
        file_md5=payload.file_md5,
        file_size_bytes=payload.file_size_bytes,
        duration_sec=payload.duration_sec,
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
