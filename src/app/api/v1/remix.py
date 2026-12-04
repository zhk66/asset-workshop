from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.asset import Asset
from app.models.auth import User
from app.schemas.api import RemixPreflightRequest
from app.services.remix_preflight import ClipCandidate, SLOTS, run_remix_preflight

router = APIRouter(prefix="/remix", tags=["remix"])


@router.post("/preflight")
async def remix_preflight(
    payload: RemixPreflightRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    all_ids = {aid for ids in payload.slot_pools.values() for aid in ids}
    assets_map: dict[int, Asset] = {}
    if all_ids:
        res = await db.execute(
            select(Asset).where(Asset.id.in_(all_ids), Asset.team_id == current_user.team_id)
        )
        for a in res.scalars().all():
            assets_map[a.id] = a

    missing_ids = all_ids - set(assets_map.keys())
    if missing_ids:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"部分素材不存在或无权访问：{sorted(missing_ids)}",
        )

    slot_candidates: dict[str, list[ClipCandidate]] = {}
    for slot in SLOTS:
        candidates: list[ClipCandidate] = []
        for aid in payload.slot_pools.get(slot, []):
            asset = assets_map[aid]
            fp = asset.file_md5 or f"asset:{asset.id}"
            candidates.append(
                ClipCandidate(
                    asset_id=asset.id,
                    title=asset.title,
                    content_fingerprint=fp,
                    rights_verified=asset.rights_verified,
                    duration_sec=asset.duration_sec,
                    product_name=asset.product_name,
                )
            )
        slot_candidates[slot] = candidates

    return run_remix_preflight(
        slot_candidates=slot_candidates,
        requested_count=payload.requested_count,
        min_hamming_distance=payload.min_hamming_distance,
        seed=payload.seed,
        min_total_duration_sec=payload.min_total_duration_sec,
        max_total_duration_sec=payload.max_total_duration_sec,
        enforce_duration_guard=payload.enforce_duration_guard,
        enforce_same_product=payload.enforce_same_product,
        min_active_slots=payload.min_active_slots,
    )
