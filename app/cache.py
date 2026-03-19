import hashlib
import json
import time
from typing import Any

import redis.asyncio as aioredis

from app.config import get_settings

settings = get_settings()

_redis_client: aioredis.Redis | None = None


def _get_client() -> aioredis.Redis:
    global _redis_client
    if _redis_client is None:
        _redis_client = aioredis.from_url(settings.redis_url, decode_responses=True)
    return _redis_client


class RedisCache:
    def __init__(self, client: aioredis.Redis) -> None:
        self._client = client

    async def get(self, key: str) -> str | None:
        return await self._client.get(key)

    async def set(self, key: str, value: str, ttl: int) -> None:
        await self._client.set(key, value, ex=ttl)

    async def get_last_sync(self, symbol: str) -> float | None:
        val = await self._client.get(f"sync:last:{symbol}")
        return float(val) if val is not None else None

    async def set_last_sync(self, symbol: str) -> None:
        await self._client.set(f"sync:last:{symbol}", str(time.time()), ex=settings.sync_cooldown_seconds)

    async def ping(self) -> bool:
        try:
            return await self._client.ping()
        except Exception:
            return False


def make_cache_key(params: dict[str, Any]) -> str:
    canonical = json.dumps(params, sort_keys=True, default=str)
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    return f"events:{digest}"


async def get_redis() -> RedisCache:
    return RedisCache(_get_client())


async def close_redis() -> None:
    global _redis_client
    if _redis_client is not None:
        await _redis_client.aclose()
        _redis_client = None
