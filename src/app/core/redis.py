from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
import uuid

import redis.asyncio as aioredis

from app.core.config import get_settings

settings = get_settings()

redis_client = aioredis.from_url(
    settings.redis_url,
    encoding="utf-8",
    decode_responses=True,
    max_connections=50,
)

_RELEASE_LUA = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""


@asynccontextmanager
async def distributed_lock(key: str, ttl_seconds: int = 10) -> AsyncIterator[bool]:
    """Acquire a short-lived Redis lock to serialize concurrent claims across API replicas."""
    token = uuid.uuid4().hex
    acquired = await redis_client.set(key, token, nx=True, ex=ttl_seconds)
    try:
        yield bool(acquired)
    finally:
        if acquired:
            await redis_client.eval(_RELEASE_LUA, 1, key, token)
