from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.core.storage import storage
from app.models.asset import Asset
from app.models.auth import User, UserRole
from app.models.production import RenderBatch, RenderJob
from app.services.batch_engine import (
    create_and_run_batch,
    create_queued_batch,
    mark_failed_jobs_queued_for_retry,
    retry_failed_jobs_in_batch,
)
from app.services.batch_queue import enqueue_render_batch, get_queue_status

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
    batch_type: Literal["lipsync_multi_scene", "slot_remix", "permutation_diff_remix"] = "lipsync_multi_scene"
    script_id: int | None = None
    job_specs: list[dict] = Field(min_length=1, max_length=100)
    postprocess: PostprocessConfig = Field(default_factory=PostprocessConfig)
    async_mode: bool = False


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


async def _get_accessible_batch(db: AsyncSession, batch_id: int, user: User) -> RenderBatch:
    res = await db.execute(
        select(RenderBatch).where(
            RenderBatch.id == batch_id,
            RenderBatch.team_id == user.team_id,
        )
    )
    batch = res.scalar_one_or_none()
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="批次不存在")
    if user.role == UserRole.EDITOR.value and batch.created_by != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="剪辑仅可查看或操作自己发起的制作批次")
    return batch


@router.get("")
async def list_batches(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    stmt = select(RenderBatch).where(RenderBatch.team_id == current_user.team_id)
    if current_user.role == UserRole.EDITOR.value:
        stmt = stmt.where(RenderBatch.created_by == current_user.id)
    res = await db.execute(
        stmt.order_by(RenderBatch.created_at.desc(), RenderBatch.id.desc()).limit(50)
    )
    return [_serialize_batch(b) for b in res.scalars().all()]


@router.get("/queue-status")
async def api_batch_queue_status(
    _current_user: User = Depends(get_current_user),
) -> dict:
    """Phase 7B: Inspect Redis ARQ queue depth and live worker heartbeat."""
    return await get_queue_status()


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_batch(
    payload: BatchCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if payload.async_mode:
        batch, jobs = await create_queued_batch(
            db=db,
            user=current_user,
            name=payload.name,
            batch_type=payload.batch_type,
            job_specs=payload.job_specs,
            script_id=payload.script_id,
            postprocess_config=payload.postprocess.model_dump(),
        )
        enq = await enqueue_render_batch(batch.id, current_user.id)
        enriched = await _load_enriched_jobs(db, jobs)
        data = _serialize_batch(batch, enriched)
        data["queue_backend"] = enq["backend"]
        data["queue_job_id"] = enq["job_id"]
        return data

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
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    batch = await _get_accessible_batch(db, batch_id, current_user)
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
    async_mode: bool = False,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    batch = await _get_accessible_batch(db, batch_id, current_user)
    if async_mode:
        batch, jobs, retried_count = await mark_failed_jobs_queued_for_retry(db, batch)
        enq = None
        if retried_count > 0:
            enq = await enqueue_render_batch(batch.id, current_user.id)
        enriched = await _load_enriched_jobs(db, jobs)
        data = _serialize_batch(batch, enriched)
        data["retried_count"] = retried_count
        if enq:
            data["queue_backend"] = enq["backend"]
            data["queue_job_id"] = enq["job_id"]
        return data

    batch, jobs, retried_count = await retry_failed_jobs_in_batch(db, batch, current_user)
    enriched = await _load_enriched_jobs(db, jobs)
    data = _serialize_batch(batch, enriched)
    data["retried_count"] = retried_count
    return data


@router.get("/{batch_id}/download-manifest")
async def batch_download_manifest(
    batch_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    batch = await _get_accessible_batch(db, batch_id, current_user)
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
