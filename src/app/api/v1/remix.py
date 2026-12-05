from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.asset import Asset
from app.models.auth import User
from app.schemas.api import PermutationRemixRequest, RemixPreflightRequest
from app.services.compliance_guardrails import load_guardrails_summary_for_prompt
from app.services.remix_preflight import (
    ClipCandidate,
    SLOT_LETTERS,
    SLOTS,
    run_permutation_diff_remix,
    run_remix_preflight,
)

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


@router.post("/permutation-plan")
async def permutation_diff_plan(
    payload: PermutationRemixRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Phase 6 variable-order permutation + multi-element visual differentiation planner:
    - Generates randomized order-sensitive permutations (ABC, BAC, CBA, ABCD...) in 90s–180s.
    - Enforces same-product & zero intra-video repeats.
    - NEVER raw-concats: mutates 2–3 visual elements (背景/主体/动作/衣服/年龄), or swaps human subject
      + all 5 dimensions when `completely_different=True`.
    """
    unique_ids = list(dict.fromkeys(payload.candidate_asset_ids))
    res = await db.execute(
        select(Asset).where(Asset.id.in_(unique_ids), Asset.team_id == current_user.team_id)
    )
    assets_map = {a.id: a for a in res.scalars().all()}
    missing_ids = [aid for aid in unique_ids if aid not in assets_map]
    if missing_ids:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"部分候选素材不存在或无权访问：{missing_ids}",
        )

    labeled: list[tuple[str, ClipCandidate]] = []
    for idx, aid in enumerate(unique_ids):
        asset = assets_map[aid]
        letter = SLOT_LETTERS[idx] if idx < len(SLOT_LETTERS) else f"P{idx + 1}"
        labeled.append(
            (
                letter,
                ClipCandidate(
                    asset_id=asset.id,
                    title=asset.title,
                    content_fingerprint=asset.file_md5 or f"asset:{asset.id}",
                    rights_verified=asset.rights_verified,
                    duration_sec=asset.duration_sec,
                    product_name=asset.product_name,
                ),
            )
        )

    guardrails = await load_guardrails_summary_for_prompt(db, current_user.team_id, top_n=6)
    return run_permutation_diff_remix(
        labeled_candidates=labeled,
        requested_count=payload.requested_count,
        min_segments=payload.min_segments,
        max_segments=payload.max_segments,
        min_total_duration_sec=payload.min_total_duration_sec,
        max_total_duration_sec=payload.max_total_duration_sec,
        enforce_duration_guard=payload.enforce_duration_guard,
        enforce_same_product=payload.enforce_same_product,
        completely_different=payload.completely_different,
        diff_dimensions_min=payload.diff_dimensions_min,
        diff_dimensions_max=payload.diff_dimensions_max,
        compliance_guardrails=guardrails,
        seed=payload.seed,
    )
