"""Ephemeral SMS geolocation short-link generator and validator (Section 8.1 & 16)."""

from __future__ import annotations

import secrets
from typing import Any

from app.config import Settings
from app.services.locks import LockAndTokenStore


class GeoTokenService:
    """Issues 8-character unguessable tokens backed by TTL storage (default 30 mins)."""

    def __init__(self, settings: Settings, store: LockAndTokenStore) -> None:
        self.settings = settings
        self.store = store

    async def issue_token(self, incident_id: str, call_sid: str) -> tuple[str, str]:
        token = secrets.token_urlsafe(6).replace("-", "x").replace("_", "y")[:8]
        await self.store.set_geo_token(
            token,
            {"incident_id": incident_id, "call_sid": call_sid},
            ttl_seconds=self.settings.geo_token_ttl_seconds,
        )
        url = f"{self.settings.public_base_url.rstrip('/')}/l/{token}"
        return token, url

    async def resolve_token(self, token: str) -> dict[str, Any] | None:
        return await self.store.get_geo_token(token)

    async def revoke_token(self, token: str) -> None:
        await self.store.delete_geo_token(token)
