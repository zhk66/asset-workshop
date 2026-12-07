import hashlib
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.core.storage import storage
from app.models.asset import Asset, AssetType, BgmTrack
from app.models.auth import User
from app.models.production import RenderBatch, RenderJob
from app.services.media_ffmpeg import concat_assets_to_finished
from app.services.remix_preflight import SLOTS


def _extract_ordered_asset_ids(combo: dict) -> list[int]:
    """Extract ordered asset IDs from either A-G slot map {'01': id, ...} or explicit 'asset_ids' list."""
    if isinstance(combo.get("asset_ids"), list) and combo["asset_ids"]:
        return [int(x) for x in combo["asset_ids"]]
    slot_ids = [int(combo[s]) for s in SLOTS if s in combo and combo[s] is not None]
    if slot_ids:
        return slot_ids
    return []


async def _execute_single_job(
    db: AsyncSession,
    batch: RenderBatch,
    job: RenderJob,
    user: User,
) -> None:
    """
    Execute a single batch render job with per-job fault isolation (1 failure never aborts the batch):
    - If `combination_json` references real asset IDs (A-G slot map or `asset_ids`), runs REAL FFmpeg
      transcode + filter + optional BGM mix + seamless concat and uploads playable MP4 to MinIO.
    - Otherwise falls back to lightweight mock output for fast pipeline/retry simulation.
    """
    combo = dict(job.combination_json or {})
    if combo.get("simulate_fail_once") and job.retry_count == 0:
        job.status = "failed"
        job.error_message = "模拟渲染异常：外部对口型/改景节点超时（可点击一键全部重跑恢复）"
        return

    ordered_ids = _extract_ordered_asset_ids(combo)
    if ordered_ids:
        try:
            a_res = await db.execute(
                select(Asset).where(Asset.id.in_(ordered_ids), Asset.team_id == user.team_id)
            )
            assets_map = {a.id: a for a in a_res.scalars().all()}
            ordered_assets = []
            for aid in ordered_ids:
                if aid not in assets_map:
                    raise ValueError(f"候选片段 #{aid} 不存在或无权访问")
                ordered_assets.append(assets_map[aid])

            products = {a.product_name.strip() for a in ordered_assets if a.product_name and a.product_name.strip()}
            if len(products) > 1:
                raise ValueError(f"同产品硬校验失败：禁止混拼不同产品片段（{' / '.join(sorted(products))}）")

            bgm_track: BgmTrack | None = None
            bgm_id = job.bgm_track_id or combo.get("bgm_track_id")
            if bgm_id is not None:
                b_res = await db.execute(
                    select(BgmTrack).where(BgmTrack.id == int(bgm_id), BgmTrack.team_id == user.team_id)
                )
                bgm_track = b_res.scalar_one_or_none()

            color_filter = str(
                combo.get("color_filter")
                or (batch.postprocess_config or {}).get("color_filter")
                or "warm_clean"
            )
            finished = await concat_assets_to_finished(
                db=db,
                user=user,
                source_assets=ordered_assets,
                title=f"{batch.name} - 成片#{job.id}",
                bgm_track=bgm_track,
                color_filter=color_filter,
            )
            job.status = "succeeded"
            job.error_message = None
            job.output_asset_id = finished.id
            return
        except Exception as exc:
            job.status = "failed"
            job.error_message = f"真实 FFmpeg 渲染失败：{exc}"
            return

    # Mock mode (for rapid pipeline testing without source video files)
    out_key = f"team_{user.team_id}/finished/batch_{batch.id}_job_{job.id}_{uuid.uuid4().hex[:8]}.mp4"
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


async def create_queued_batch(
    db: AsyncSession,
    user: User,
    name: str,
    batch_type: str,
    job_specs: list[dict],
    script_id: int | None = None,
    postprocess_config: dict | None = None,
) -> tuple[RenderBatch, list[RenderJob]]:
    """Phase 7B: Persist batch + jobs immediately as `queued` (<20ms) for non-blocking async execution."""
    batch = RenderBatch(
        team_id=user.team_id,
        name=name,
        batch_type=batch_type,
        script_id=script_id,
        total_jobs=len(job_specs),
        succeeded_jobs=0,
        failed_jobs=0,
        status="queued",
        postprocess_config=postprocess_config or {},
        created_by=user.id,
    )
    db.add(batch)
    await db.flush()

    jobs: list[RenderJob] = []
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
        jobs.append(job)

    await db.commit()
    await db.refresh(batch)
    for j in jobs:
        await db.refresh(j)
    return batch, jobs


async def mark_failed_jobs_queued_for_retry(
    db: AsyncSession,
    batch: RenderBatch,
) -> tuple[RenderBatch, list[RenderJob], int]:
    """Phase 7B: Re-queue only failed jobs inside an existing batch so worker retries them asynchronously."""
    res = await db.execute(
        select(RenderJob)
        .where(RenderJob.batch_id == batch.id)
        .order_by(RenderJob.id.asc())
    )
    all_jobs = list(res.scalars().all())
    retried = 0
    for j in all_jobs:
        if j.status == "failed":
            j.retry_count += 1
            j.status = "queued"
            j.error_message = None
            retried += 1
    if retried > 0:
        batch.status = "queued"
        batch.failed_jobs = 0
    await db.commit()
    await db.refresh(batch)
    return batch, all_jobs, retried


async def execute_batch_by_id(batch_id: int, user_id: int) -> dict:
    """
    Phase 7B Worker Executor: runs queued RenderJobs inside a dedicated session,
    committing progress after EACH job so frontend polling sees real-time progress.
    """
    async with AsyncSessionLocal() as db:
        b_res = await db.execute(select(RenderBatch).where(RenderBatch.id == batch_id))
        batch = b_res.scalar_one_or_none()
        u_res = await db.execute(select(User).where(User.id == user_id))
        user = u_res.scalar_one_or_none()
        if batch is None or user is None:
            return {"batch_id": batch_id, "status": "not_found"}

        batch.status = "running"
        await db.commit()

        j_res = await db.execute(
            select(RenderJob)
            .where(RenderJob.batch_id == batch.id, RenderJob.status == "queued")
            .order_by(RenderJob.id.asc())
        )
        pending_jobs = list(j_res.scalars().all())

        for job in pending_jobs:
            job.status = "running"
            await db.commit()
            await _execute_single_job(db, batch, job, user)
            await _refresh_batch_counters(db, batch)
            if any(j.status == "queued" for j in pending_jobs):
                # Keep status as running while remaining jobs are still queued
                if batch.succeeded_jobs + batch.failed_jobs < batch.total_jobs:
                    batch.status = "running"
            await db.commit()

        await _refresh_batch_counters(db, batch)
        await db.commit()
        return {
            "batch_id": batch.id,
            "status": batch.status,
            "total_jobs": batch.total_jobs,
            "succeeded_jobs": batch.succeeded_jobs,
            "failed_jobs": batch.failed_jobs,
        }
