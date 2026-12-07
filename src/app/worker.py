"""
Phase 7B: Standalone Redis ARQ Worker for non-blocking FFmpeg batch rendering.

Run locally or inside Docker:
    uv run arq app.worker.WorkerSettings
"""
from app.core.config import get_settings
from app.services.batch_engine import execute_batch_by_id
from app.services.batch_queue import get_arq_redis_settings


async def run_render_batch_task(_ctx: dict, batch_id: int, user_id: int) -> dict:
    return await execute_batch_by_id(batch_id, user_id)


_settings = get_settings()


class WorkerSettings:
    functions = [run_render_batch_task]
    redis_settings = get_arq_redis_settings()
    queue_name = _settings.arq_queue_name
    max_jobs = _settings.arq_max_jobs
    job_timeout = 1800
    health_check_interval = 15
    keep_result = 3600
