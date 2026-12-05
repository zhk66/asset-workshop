from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.asset import Asset
from app.models.auth import User, UserRole
from app.schemas.api import WorkflowStage1Request, WorkflowStage2Request
from app.services.workflow_canvas import build_stage1_workflow_plan, execute_stage2_workflow

router = APIRouter(prefix="/workflows", tags=["workflows"])


@router.post("/stage1-plan")
async def create_stage1_plan(
    payload: WorkflowStage1Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(Asset).where(Asset.id == payload.reference_asset_id, Asset.team_id == current_user.team_id)
    )
    ref_asset = res.scalar_one_or_none()
    if ref_asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="参考视频素材不存在或无权访问")

    return await build_stage1_workflow_plan(
        db=db,
        user=current_user,
        reference_asset=ref_asset,
        product_name=payload.product_name,
        product_image_url=payload.product_image_url,
        production_mode=payload.production_mode,
        completely_different=payload.completely_different,
        variant_count=payload.variant_count,
        user_instruction=payload.user_instruction,
    )


@router.post("/stage2-execute")
async def run_stage2_execute(
    payload: WorkflowStage2Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if payload.output_action == "create_task" and current_user.role not in (
        UserRole.ADMIN.value,
        UserRole.OPERATOR.value,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="仅运营或运营主管可直接通过画布派发复刻任务，剪辑请使用【生成方案】或【发起自主生产批次】。",
        )

    res = await db.execute(
        select(Asset).where(Asset.id == payload.reference_asset_id, Asset.team_id == current_user.team_id)
    )
    ref_asset = res.scalar_one_or_none()
    if ref_asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="参考视频素材不存在或无权访问")

    return await execute_stage2_workflow(
        db=db,
        user=current_user,
        reference_asset=ref_asset,
        reverse_prompt=payload.reverse_prompt,
        rewritten_script=payload.rewritten_script,
        product_name=payload.product_name,
        production_mode=payload.production_mode,
        completely_different=payload.completely_different,
        variant_count=payload.variant_count,
        output_action=payload.output_action,
        candidate_asset_ids=payload.candidate_asset_ids,
        priority_stars=payload.priority_stars,
    )
