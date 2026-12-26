"""Distributed ambulance lock & ephemeral geo-token store (Redis)."""

from __future__ import annotations

import json
import uuid
from typing import Any, Protocol


class LockAndTokenStore(Protocol):
    async def acquire_ambulance_lock(self, ambulance_id: str, ttl_seconds: int = 20) -> str | None: ...

    async def release_ambulance_lock(self, ambulance_id: str, owner_token: str) -> None: ...

    async def set_geo_token(self, token: str, payload: dict[str, Any], ttl_seconds: int = 1800) -> None: ...

    async def get_geo_token(self, token: str) -> dict[str, Any] | None: ...

    async def delete_geo_token(self, token: str) -> None: ...

    async def aclose(self) -> None: ...


class RedisLockAndTokenStore:
    """Redis-backed distributed lock (`NX`, `EX`) and 30-min geo-token store."""

    _RELEASE_LUA = (
        "if redis.call('get', KEYS[1]) == ARGV[1] then "
        "return redis.call('del', KEYS[1]) else return 0 end"
    )

    def __init__(self, redis_url: str) -> None:
        import redis.asyncio as aioredis

        self._client = aioredis.from_url(redis_url, decode_responses=True)

    @staticmethod
    def _lock_key(ambulance_id: str) -> str:
        return f"lock:ambulance:{ambulance_id}"

    @staticmethod
    def _token_key(token: str) -> str:
        return f"geo_token:{token}"

    async def acquire_ambulance_lock(self, ambulance_id: str, ttl_seconds: int = 20) -> str | None:
        owner_token = uuid.uuid4().hex
        acquired = await self._client.set(
            self._lock_key(ambulance_id),
            owner_token,
            nx=True,
            ex=ttl_seconds,
        )
        return owner_token if acquired else None

    async def release_ambulance_lock(self, ambulance_id: str, owner_token: str) -> None:
        await self._client.eval(self._RELEASE_LUA, 1, self._lock_key(ambulance_id), owner_token)

    async def set_geo_token(self, token: str, payload: dict[str, Any], ttl_seconds: int = 1800) -> None:
        await self._client.setex(self._token_key(token), ttl_seconds, json.dumps(payload))

    async def get_geo_token(self, token: str) -> dict[str, Any] | None:
        raw = await self._client.get(self._token_key(token))
        if not raw:
            return None
        return json.loads(raw)

    async def delete_geo_token(self, token: str) -> None:
        await self._client.delete(self._token_key(token))

    async def aclose(self) -> None:
        await self._client.aclose()


async def build_lock_store(redis_url: str) -> LockAndTokenStore:
    """Connect to Redis. Startup fails if it cannot be reached."""
    store = RedisLockAndTokenStore(redis_url)
    await store._client.ping()
    return store
