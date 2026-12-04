from fastapi import APIRouter
from sqlalchemy import text

from app.core.database import AsyncSessionLocal
from app.core.redis import redis_client
from app.core.storage import storage

router = APIRouter(tags=["health"])


@router.get("/health")
async def health_check() -> dict:
    db_ok = False
    redis_ok = False
    s3_ok = False

    try:
        async with AsyncSessionLocal() as session:
            await session.execute(text("SELECT 1"))
            db_ok = True
    except Exception:
        db_ok = False

    try:
        redis_ok = bool(await redis_client.ping())
    except Exception:
        redis_ok = False

    try:
        s3_ok = storage.check_health()
    except Exception:
        s3_ok = False

    overall = "ok" if (db_ok and redis_ok and s3_ok) else "degraded"
    return {
        "status": overall,
        "services": {
            "postgres": db_ok,
            "redis": redis_ok,
            "minio": s3_ok,
        },
    }
