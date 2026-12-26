"""Access control for the voice agent. Callers' pages are public; everything else needs a key."""

from __future__ import annotations

import base64
import hmac
from typing import Any

from starlette.responses import JSONResponse

from app import tokens
from app.config import Settings

_PUBLIC = {"/", "/voice-test", "/health", "/api/v1/auth/login", "/api/v1/exotel/fallback",
           "/api/v1/exotel/next",
           "/api/v1/webhooks/exotel/sms-status"}
# The location link token in these paths is the credential.
_PUBLIC_PREFIXES = ("/l/", "/src/", "/api/v1/location-link/")


def _same(a: str, b: str) -> bool:
    return bool(b) and hmac.compare_digest(a.encode(), b.encode())


class AuthMiddleware:
    def __init__(self, app: Any, settings: Settings) -> None:
        self.app = app
        self.settings = settings

    def _allowed(self, scope: dict[str, Any], headers: dict[str, str]) -> bool:
        s = self.settings
        if scope["path"] == "/ws/exotel":
            # Exotel turns wss://user:password@host/ws/exotel into a Basic header.
            expected = base64.b64encode(f"{s.exotel_stream_user}:{s.exotel_stream_password}".encode()).decode()
            return bool(s.exotel_stream_password) and _same(headers.get("authorization", ""), f"Basic {expected}")
        if _same(headers.get("x-service-key", ""), s.service_key):
            return True
        claims = tokens.verify(tokens.from_request(headers, scope.get("subprotocols", [])), s.auth_secret)
        return bool(claims) and claims.get("role") == "staff"

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        path = scope.get("path", "")
        if scope["type"] not in {"http", "websocket"} or path in _PUBLIC or path.startswith(_PUBLIC_PREFIXES):
            return await self.app(scope, receive, send)
        headers = {k.decode().lower(): v.decode("latin-1") for k, v in scope["headers"]}
        if not self._allowed(scope, headers):
            if scope["type"] == "websocket":
                return await send({"type": "websocket.close", "code": 4401})
            return await JSONResponse({"detail": "Sign in first"}, 401)(scope, receive, send)

        async def send_with_subprotocol(message: dict[str, Any]) -> None:
            if message["type"] == "websocket.accept" and "bearer" in scope.get("subprotocols", []):
                message = {**message, "subprotocol": "bearer"}
            await send(message)

        await self.app(scope, receive, send_with_subprotocol)
