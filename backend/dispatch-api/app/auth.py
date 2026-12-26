"""Deny-by-default access control for dispatch-api, plus password storage."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Any

from starlette.responses import JSONResponse

from app import tokens

STAFF_TTL_S = 12 * 3600
DRIVER_TTL_S = 30 * 24 * 3600
_PUBLIC = {"/health", "/api/v1/auth/login"}
# The driver web page itself; everything it loads data from still needs the driver to sign in.
_DRIVER_WEB = {"/driver", "/driver/", "/driver/app.js", "/driver/style.css", "/driver/ambulance.svg"}
_DRIVER_PATHS = ("/api/v1/driver/", "/api/v1/auth/")
_failures: dict[str, list[float]] = {}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${digest.hex()}"


def password_matches(password: str, stored: str) -> bool:
    salt, _, digest = stored.partition("$")
    check = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    return hmac.compare_digest(check.hex(), digest)


def too_many_attempts(username: str) -> bool:
    """Five wrong passwords lock the name for five minutes."""
    recent = [t for t in _failures.get(username, []) if time.monotonic() - t < 300]
    _failures[username] = recent
    return len(recent) >= 5


def record_failure(username: str) -> None:
    _failures.setdefault(username, []).append(time.monotonic())


class AuthMiddleware:
    """Every HTTP and WebSocket request needs the service key or a login token."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] not in {"http", "websocket"} or scope.get("method") == "OPTIONS" or scope["path"] in _PUBLIC | _DRIVER_WEB:
            return await self.app(scope, receive, send)

        container = scope["app"].state.container
        settings = container.settings
        headers = {k.decode().lower(): v.decode("latin-1") for k, v in scope["headers"]}
        key = headers.get("x-service-key", "")
        principal: dict[str, Any] | None = None
        if key and settings.service_key and hmac.compare_digest(key.encode(), settings.service_key.encode()):
            principal = {"role": "service"}
        else:
            claims = tokens.verify(tokens.from_request(headers, scope.get("subprotocols", [])), settings.auth_secret)
            if claims:
                # Looked up every time, so removing a user takes effect at once.
                user = await container.repo.get_user(claims["sub"])
                if user:
                    principal = user

        path = scope["path"]
        status = 401 if principal is None else 200
        if principal and principal["role"] == "driver":
            own_socket = path == f"/ws/driver/{principal['ambulance_id']}"
            if not (own_socket or path.startswith(_DRIVER_PATHS)):
                status = 403
        if status != 200:
            if scope["type"] == "websocket":
                return await send({"type": "websocket.close", "code": 4000 + status})
            detail = "Sign in first" if status == 401 else "Not allowed for this account"
            return await JSONResponse({"detail": detail}, status)(scope, receive, send)

        scope.setdefault("state", {})["principal"] = principal

        async def send_with_subprotocol(message: dict[str, Any]) -> None:
            if message["type"] == "websocket.accept" and "bearer" in scope.get("subprotocols", []):
                message = {**message, "subprotocol": "bearer"}
            await send(message)

        await self.app(scope, receive, send_with_subprotocol)
