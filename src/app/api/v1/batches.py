from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import require_roles
from app.core.storage import storage
from app.models.asset import Asset
from app.models.auth import User, UserRole
from app.models.production import RenderBatch, RenderJob
from app.services.batch_engine import create_and_run_batch, retry_failed_jobs_in_batch

router = APIRouter(prefix="/batches", tags=["batches"])


class PostprocessConfig(BaseModel):
    transcode_h264_9_16: bool = True
    color_filter: Literal["none", "warm_clean", "cool_sharp", "vivid_ad"] = "warm_clean"
    overlay_sticker: str | None = None
    reference_asset_id: int | None = None
    background_prompt: str | None = None
    product_replace_prompt: str | None = None


class BatchCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    batch_type: Literal["lipsync_multi_scene", "slot_remix"] = "lipsync_multi_scene"
    script_id: int | None = None
    job_specs: list[dict] = Field(min_length=1, max_length=100)
    postprocess: PostprocessConfig = Field(default_factory=PostprocessConfig)


def _serialize_job(job: RenderJob, output_asset: Asset | None = None) -> dict:
    return {
        "id": job.id,
        "batch_id": job.batch_id,
        "status": job.status,
        "retry_count": job.retry_count,
        "error_message": job.error_message,
        "bgm_track_id": job.bgm_track_id,
        "combination": job.combination_json,
        "output_asset_id": job.output_asset_id,
        "output_title": output_asset.title if output_asset else None,
        "download_url": (
            storage.generate_preview_url(output_asset.object_key, expires_in=3600)
            if output_asset
            else None
        ),
    }


def _serialize_batch(batch: RenderBatch, jobs: list[dict] | None = None) -> dict:
    data = {
        "id": batch.id,
        "name": batch.name,
        "batch_type": batch.batch_type,
        "script_id": batch.script_id,
        "total_jobs": batch.total_jobs,
        "succeeded_jobs": batch.succeeded_jobs,
        "failed_jobs": batch.failed_jobs,
        "status": batch.status,
        "postprocess": batch.postprocess_config,
        "created_at": batch.created_at,
    }
    if jobs is not None:
        data["jobs"] = jobs
        data["failed_list"] = [j for j in jobs if j["status"] == "failed"]
    return data


async def _load_enriched_jobs(db: AsyncSession, jobs: list[RenderJob]) -> list[dict]:
    out_ids = [j.output_asset_id for j in jobs if j.output_asset_id is not None]
    assets_map: dict[int, Asset] = {}
    if out_ids:
        a_res = await db.execute(select(Asset).where(Asset.id.in_(out_ids)))
        assets_map = {a.id: a for a in a_res.scalars().all()}
    return [_serialize_job(j, assets_map.get(j.output_asset_id or -1)) for j in jobs]


@router.get("")
async def list_batches(
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    res = await db.execute(
        select(RenderBatch)
        .where(RenderBatch.team_id == current_user.team_id)
        .order_by(RenderBatch.created_at.desc(), RenderBatch.id.desc())
        .limit(50)
    )
    return [_serialize_batch(b) for b in res.scalars().all()]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_batch(
    payload: BatchCreateRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    batch, jobs = await create_and_run_batch(
        db=db,
        user=current_user,
        name=payload.name,
        batch_type=payload.batch_type,
        job_specs=payload.job_specs,
        script_id=payload.script_id,
        postprocess_config=payload.postprocess.model_dump(),
    )
    enriched = await _load_enriched_jobs(db, jobs)
    return _serialize_batch(batch, enriched)


@router.get("/{batch_id}")
async def get_batch_detail(
    batch_id: int,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(RenderBatch).where(
            RenderBatch.id == batch_id,
            RenderBatch.team_id == current_user.team_id,
        )
    )
    batch = res.scalar_one_or_none()
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="批次不存在")

    j_res = await db.execute(
        select(RenderJob)
        .where(RenderJob.batch_id == batch.id)
        .order_by(RenderJob.id.asc())
    )
    enriched = await _load_enriched_jobs(db, list(j_res.scalars().all()))
    return _serialize_batch(batch, enriched)


@router.post("/{batch_id}/retry-failed")
async def retry_failed_batch_jobs(
    batch_id: int,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(RenderBatch).where(
            RenderBatch.id == batch_id,
            RenderBatch.team_id == current_user.team_id,
        )
    )
    batch = res.scalar_one_or_none()
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="批次不存在")

    batch, jobs, retried_count = await retry_failed_jobs_in_batch(db, batch, current_user)
    enriched = await _load_enriched_jobs(db, jobs)
    data = _serialize_batch(batch, enriched)
    data["retried_count"] = retried_count
    return data


@router.get("/{batch_id}/download-manifest")
async def batch_download_manifest(
    batch_id: int,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(RenderBatch).where(
            RenderBatch.id == batch_id,
            RenderBatch.team_id == current_user.team_id,
        )
    )
    batch = res.scalar_one_or_none()
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="批次不存在")

    j_res = await db.execute(
        select(RenderJob, Asset)
        .join(Asset, Asset.id == RenderJob.output_asset_id)
        .where(RenderJob.batch_id == batch.id, RenderJob.status == "succeeded")
        .order_by(RenderJob.id.asc())
    )
    files = [
        {
            "job_id": job.id,
            "asset_id": asset.id,
            "filename": f"{asset.title}.mp4",
            "duration_sec": asset.duration_sec,
            "download_url": storage.generate_preview_url(asset.object_key, expires_in=3600),
        }
        for job, asset in j_res.all()
    ]
    return {"batch_id": batch.id, "batch_name": batch.name, "count": len(files), "files": files}
