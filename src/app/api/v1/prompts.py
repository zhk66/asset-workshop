from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.asset import Asset
from app.models.auth import User
from app.services.compliance_guardrails import (
    load_guardrails_summary_for_prompt,
    sync_deduplicated_guardrails_file,
)
from app.services.prompt_templates import generate_batch_prompts, list_prompt_templates

router = APIRouter(prefix="/prompts", tags=["prompts-replication"])


class BatchPromptRequest(BaseModel):
    asset_id: int | None = None
    target_title: str = Field(default="爆款参考视频", max_length=200)
    product_name: str = Field(default="", max_length=128)
    production_mode: Literal["remix", "generate"] = "generate"
    template_code: str | None = None
    count: int = Field(default=6, ge=1, le=20)
    granularities: list[Literal["coarse", "medium", "fine"]] = Field(
        default_factory=lambda: ["coarse", "medium", "fine"]
    )
    extra_notes: str | None = None


@router.get("/templates")
async def api_list_templates(
    production_mode: str | None = None,
    _current_user: User = Depends(get_current_user),
) -> list[dict]:
    return list_prompt_templates(production_mode=production_mode)


@router.post("/batch-generate")
async def api_batch_generate_prompts(
    payload: BatchPromptRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Available to editors, operators, and admins:
    Batch-generates 1..20 selectable prompts across coarse/medium/fine granularities,
    automatically grounded in the team's deduplicated compliance guardrails file.
    """
    target_title = payload.target_title
    product_name = payload.product_name

    if payload.asset_id is not None:
        res = await db.execute(
            select(Asset).where(Asset.id == payload.asset_id, Asset.team_id == current_user.team_id)
        )
        asset = res.scalar_one_or_none()
        if asset is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标参考视频不存在")
        target_title = asset.title
        if not product_name and asset.product_name:
            product_name = asset.product_name

    redlines = await load_guardrails_summary_for_prompt(db, current_user.team_id)
    prompts = generate_batch_prompts(
        target_title=target_title,
        product_name=product_name,
        production_mode=payload.production_mode,
        template_code=payload.template_code,
        count=payload.count,
        granularities=list(payload.granularities),
        compliance_rules=redlines,
        extra_notes=payload.extra_notes,
    )
    return {
        "target_title": target_title,
        "product_name": product_name,
        "production_mode": payload.production_mode,
        "applied_guardrails_count": len(redlines),
        "prompts": prompts,
    }


@router.get("/guardrails")
async def api_get_guardrails(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Fetch & sync the deduplicated compliance guardrails file (stored in MinIO/NAS)."""
    return await sync_deduplicated_guardrails_file(db, current_user.team_id)
