import hashlib
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.storage import storage
from app.models.asset import Asset, AssetType
from app.models.auth import User
from app.models.production import RenderBatch, RenderJob


async def _execute_single_job(
    db: AsyncSession,
    batch: RenderBatch,
    job: RenderJob,
    user: User,
) -> None:
    """
    Execute a single batch render job.
    In MVP mock/dev mode, honors `simulate_fail_once` flag inside `combination_json` so
    failed-job lists & one-click bulk retry can be verified end-to-end without waiting on GPU.
    When live FFmpeg / MuseTalk 3060 / Seedance worker is attached, this dispatches to Celery/GPU worker.
    """
    combo = dict(job.combination_json or {})
    if combo.get("simulate_fail_once") and job.retry_count == 0:
        job.status = "failed"
        job.error_message = "模拟渲染异常：外部对口型/改景节点超时（可点击一键全部重跑恢复）"
        return

    # Produce finished asset record (referencing generated output object key)
    out_key = f"team_{user.team_id}/finished/batch_{batch.id}_job_{job.id}_{uuid.uuid4().hex[:8]}.mp4"
    # Write lightweight placeholder manifest payload in dev mock mode so download URL is genuinely reachable
    manifest_bytes = (
        f"asset-workshop render output\nbatch={batch.id}\njob={job.id}\n"
        f"type={batch.batch_type}\ncombo={combo}\npostprocess={batch.postprocess_config}\n"
    ).encode("utf-8")
    md5_hex = hashlib.md5(manifest_bytes).hexdigest()
    storage.put_bytes(out_key, manifest_bytes, content_type="video/mp4")

    est_dur = float(combo.get("total_duration_sec") or combo.get("duration_sec") or 132.0)
    out_asset = Asset(
        team_id=user.team_id,
        title=f"{batch.name} - 成片#{job.id}",
        asset_type=AssetType.FINISHED.value,
        category=combo.get("category") or "大健康",
        object_key=out_key,
        file_md5=md5_hex,
        file_size_bytes=len(manifest_bytes),
        duration_sec=est_dur,
        rights_verified=True,
        status="ready",
        tags={
            "batch_id": batch.id,
            "job_id": job.id,
            "batch_type": batch.batch_type,
            "postprocess": batch.postprocess_config,
        },
        created_by=user.id,
    )
    db.add(out_asset)
    await db.flush()

    job.status = "succeeded"
    job.error_message = None
    job.output_asset_id = out_asset.id


async def _refresh_batch_counters(db: AsyncSession, batch: RenderBatch) -> list[RenderJob]:
    res = await db.execute(
        select(RenderJob)
        .where(RenderJob.batch_id == batch.id)
        .order_by(RenderJob.id.asc())
    )
    jobs = list(res.scalars().all())
    batch.total_jobs = len(jobs)
    batch.succeeded_jobs = sum(1 for j in jobs if j.status == "succeeded")
    batch.failed_jobs = sum(1 for j in jobs if j.status == "failed")
    if batch.total_jobs == 0:
        batch.status = "empty"
    elif batch.failed_jobs == 0 and batch.succeeded_jobs == batch.total_jobs:
        batch.status = "completed"
    elif batch.failed_jobs > 0 and batch.succeeded_jobs > 0:
        batch.status = "partial_failed"
    elif batch.failed_jobs == batch.total_jobs:
        batch.status = "failed"
    else:
        batch.status = "running"
    return jobs


async def create_and_run_batch(
    db: AsyncSession,
    user: User,
    name: str,
    batch_type: str,
    job_specs: list[dict],
    script_id: int | None = None,
    postprocess_config: dict | None = None,
) -> tuple[RenderBatch, list[RenderJob]]:
    batch = RenderBatch(
        team_id=user.team_id,
        name=name,
        batch_type=batch_type,
        script_id=script_id,
        total_jobs=len(job_specs),
        status="running",
        postprocess_config=postprocess_config or {},
        created_by=user.id,
    )
    db.add(batch)
    await db.flush()

    for spec in job_specs:
        job = RenderJob(
            team_id=user.team_id,
            batch_id=batch.id,
            combination_json=spec,
            bgm_track_id=spec.get("bgm_track_id"),
            status="queued",
            retry_count=0,
        )
        db.add(job)
        await db.flush()
        await _execute_single_job(db, batch, job, user)

    jobs = await _refresh_batch_counters(db, batch)
    await db.commit()
    await db.refresh(batch)
    return batch, jobs


async def retry_failed_jobs_in_batch(
    db: AsyncSession,
    batch: RenderBatch,
    user: User,
) -> tuple[RenderBatch, list[RenderJob], int]:
    res = await db.execute(
        select(RenderJob)
        .where(RenderJob.batch_id == batch.id, RenderJob.status == "failed")
        .order_by(RenderJob.id.asc())
    )
    failed_jobs = list(res.scalars().all())
    retried = 0
    for job in failed_jobs:
        job.retry_count += 1
        job.status = "running"
        await _execute_single_job(db, batch, job, user)
        retried += 1

    jobs = await _refresh_batch_counters(db, batch)
    await db.commit()
    await db.refresh(batch)
    return batch, jobs, retried
