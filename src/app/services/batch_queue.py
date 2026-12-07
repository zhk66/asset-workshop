import asyncio
import logging

from arq import create_pool
from arq.connections import RedisSettings

from app.core.config import get_settings
from app.services.batch_engine import execute_batch_by_id

logger = logging.getLogger(__name__)

# Keep strong references to in-process fallback tasks so GC never drops them mid-run
_local_bg_tasks: set[asyncio.Task] = set()


def get_arq_redis_settings() -> RedisSettings:
    settings = get_settings()
    return RedisSettings.from_dsn(settings.redis_url)


async def get_queue_status() -> dict:
    """Inspect Ubuntu Redis ARQ queue depth and live worker heartbeat."""
    settings = get_settings()
    queue_name = settings.arq_queue_name
    health_key = f"{queue_name}:health-check"
    try:
        pool = await create_pool(get_arq_redis_settings())
        try:
            health_raw = await pool.get(health_key)
            queued_count = int(await pool.zcard(queue_name))
        finally:
            await pool.aclose()
        return {
            "redis_connected": True,
            "worker_online": health_raw is not None,
            "worker_health": health_raw.decode("utf-8", errors="ignore") if isinstance(health_raw, bytes) else health_raw,
            "queued_jobs": queued_count,
            "queue_name": queue_name,
            "max_jobs": settings.arq_max_jobs,
        }
    except Exception as exc:
        return {
            "redis_connected": False,
            "worker_online": False,
            "worker_health": None,
            "queued_jobs": 0,
            "queue_name": queue_name,
            "max_jobs": settings.arq_max_jobs,
            "error": str(exc),
        }


async def enqueue_render_batch(batch_id: int, user_id: int) -> dict:
    """
    Push batch render work into Redis ARQ queue when an ARQ worker is online.
    If no standalone ARQ worker heartbeat is detected (e.g. lightweight dev launch),
    automatically fall back to an in-process background asyncio task so jobs never stall.
    """
    settings = get_settings()
    queue_name = settings.arq_queue_name
    health_key = f"{queue_name}:health-check"

    try:
        pool = await create_pool(get_arq_redis_settings())
        try:
            worker_alive = (await pool.get(health_key)) is not None
            if worker_alive:
                job = await pool.enqueue_job(
                    "run_render_batch_task",
                    batch_id,
                    user_id,
                    _queue_name=queue_name,
                )
                return {
                    "backend": "redis_arq",
                    "job_id": job.job_id if job else f"arq-{batch_id}",
                }
        finally:
            await pool.aclose()
    except Exception as exc:
        logger.warning("Redis ARQ enqueue failed, falling back to local background task: %s", exc)

    task = asyncio.create_task(execute_batch_by_id(batch_id, user_id))
    _local_bg_tasks.add(task)
    task.add_done_callback(_local_bg_tasks.discard)
    return {"backend": "local_bg", "job_id": f"local-{batch_id}"}
