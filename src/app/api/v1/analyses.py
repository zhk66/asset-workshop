from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import require_roles
from app.models.asset import Asset, AssetAnalysis
from app.models.auth import User, UserRole
from app.schemas.api import Otc12SemanticRequest
from app.services.analyzer import analyze_asset_once, analyze_otc12_semantic

router = APIRouter(prefix="/analyses", tags=["analyses"])


def _serialize(a: AssetAnalysis, asset: Asset | None = None, reused: bool = False) -> dict:
    return {
        "id": a.id,
        "asset_id": a.asset_id,
        "asset_title": asset.title if asset else None,
        "category": asset.category if asset else None,
        "status": a.status,
        "asr_text": a.asr_text,
        "segments": a.segments_json,
        "highlights": a.highlights_json,
        "hook_type": a.hook_type,
        "selling_points": a.selling_points,
        "provider_model": a.provider_model,
        "reused_from_cache": reused,
        "updated_at": a.updated_at,
    }


@router.get("")
async def list_analyses(
    category: str | None = None,
    hook_type: str | None = None,
    keyword: str | None = None,
    limit: int = Query(default=30, ge=1, le=100),
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    stmt = (
        select(AssetAnalysis, Asset)
        .join(Asset, Asset.id == AssetAnalysis.asset_id)
        .where(AssetAnalysis.team_id == current_user.team_id)
    )
    if category:
        stmt = stmt.where(Asset.category == category)
    if hook_type:
        stmt = stmt.where(AssetAnalysis.hook_type.ilike(f"%{hook_type}%"))
    if keyword:
        stmt = stmt.where(Asset.title.ilike(f"%{keyword}%") | AssetAnalysis.asr_text.ilike(f"%{keyword}%"))
    stmt = stmt.order_by(AssetAnalysis.updated_at.desc()).limit(limit)
    rows = (await db.execute(stmt)).all()
    return [_serialize(an, asset, reused=True) for an, asset in rows]


@router.get("/{asset_id}")
async def get_asset_analysis(
    asset_id: int,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(AssetAnalysis, Asset)
        .join(Asset, Asset.id == AssetAnalysis.asset_id)
        .where(AssetAnalysis.asset_id == asset_id, AssetAnalysis.team_id == current_user.team_id)
    )
    row = res.first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="该素材尚未完成拆解")
    return _serialize(row[0], row[1], reused=True)


@router.post("/{asset_id}/run")
async def run_asset_analysis(
    asset_id: int,
    force: bool = False,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(Asset).where(Asset.id == asset_id, Asset.team_id == current_user.team_id)
    )
    asset = res.scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="素材不存在")

    analysis, reused = await analyze_asset_once(db, asset=asset, force=force)
    return _serialize(analysis, asset=asset, reused=reused)


@router.post("/{asset_id}/otc12-semantic")
async def run_otc12_semantic_analysis(
    asset_id: int,
    payload: Otc12SemanticRequest | None = None,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Independent Gemma4 OTC 12-station semantic breakdown endpoint.
    Strictly separated from A-G production remix orchestration: preserves original order,
    native ASR timestamps, and outputs strict 5-field JSON objects.
    """
    res = await db.execute(
        select(Asset).where(Asset.id == asset_id, Asset.team_id == current_user.team_id)
    )
    asset = res.scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="素材不存在")

    req = payload or Otc12SemanticRequest()
    raw_slices = [s.model_dump() for s in req.asr_slices] if req.asr_slices else None
    return await analyze_otc12_semantic(
        db=db,
        asset=asset,
        asr_slices=raw_slices,
        force=req.force,
    )
