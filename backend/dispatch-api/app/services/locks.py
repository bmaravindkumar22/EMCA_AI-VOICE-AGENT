"""Distributed ambulance lock & ephemeral geo-token store (Redis + in-memory fallback)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any, Protocol

logger = logging.getLogger(__name__)


class LockAndTokenStore(Protocol):
    async def acquire_ambulance_lock(self, ambulance_id: str, ttl_seconds: int = 20) -> str | None: ...

    async def release_ambulance_lock(self, ambulance_id: str, owner_token: str) -> None: ...

    async def set_geo_token(self, token: str, payload: dict[str, Any], ttl_seconds: int = 1800) -> None: ...

    async def get_geo_token(self, token: str) -> dict[str, Any] | None: ...

    async def delete_geo_token(self, token: str) -> None: ...

    async def aclose(self) -> None: ...


class InMemoryLockAndTokenStore:
    """Thread/task-safe in-memory lock & TTL token store for local dev and tests."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._ambulance_locks: dict[str, tuple[str, float]] = {}
        self._geo_tokens: dict[str, tuple[dict[str, Any], float]] = {}

    async def acquire_ambulance_lock(self, ambulance_id: str, ttl_seconds: int = 20) -> str | None:
        async with self._lock:
            now = time.monotonic()
            existing = self._ambulance_locks.get(ambulance_id)
            if existing is not None and existing[1] > now:
                return None
            owner_token = uuid.uuid4().hex
            self._ambulance_locks[ambulance_id] = (owner_token, now + ttl_seconds)
            return owner_token

    async def release_ambulance_lock(self, ambulance_id: str, owner_token: str) -> None:
        async with self._lock:
            existing = self._ambulance_locks.get(ambulance_id)
            if existing is not None and existing[0] == owner_token:
                self._ambulance_locks.pop(ambulance_id, None)

    async def set_geo_token(self, token: str, payload: dict[str, Any], ttl_seconds: int = 1800) -> None:
        async with self._lock:
            self._geo_tokens[token] = (dict(payload), time.monotonic() + ttl_seconds)

    async def get_geo_token(self, token: str) -> dict[str, Any] | None:
        async with self._lock:
            entry = self._geo_tokens.get(token)
            if entry is None:
                return None
            payload, expires_at = entry
            if time.monotonic() > expires_at:
                self._geo_tokens.pop(token, None)
                return None
            return dict(payload)

    async def delete_geo_token(self, token: str) -> None:
        async with self._lock:
            self._geo_tokens.pop(token, None)

    async def aclose(self) -> None:
        return None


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
    """Connect to Redis if configured and reachable; otherwise fall back safely to memory."""
    if not redis_url:
        return InMemoryLockAndTokenStore()
    try:
        store = RedisLockAndTokenStore(redis_url)
        await store._client.ping()
        return store
    except Exception as exc:
        logger.warning("Redis unavailable (%s); falling back to InMemoryLockAndTokenStore.", exc)
        return InMemoryLockAndTokenStore()
