"""Signed login tokens. Both services use the same format and AUTH_SECRET."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any


def _sign(body: str, secret: str) -> str:
    return hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()


def issue(claims: dict[str, Any], secret: str, ttl_seconds: int) -> str:
    payload = {**claims, "exp": int(time.time()) + ttl_seconds}
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"{body}.{_sign(body, secret)}"


def verify(token: str, secret: str) -> dict[str, Any] | None:
    """Return the claims, or None if the token is missing, forged or expired."""
    body, _, signature = token.partition(".")
    if not secret or not signature or not hmac.compare_digest(signature.encode(), _sign(body, secret).encode()):
        return None
    claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    return claims if claims.get("exp", 0) > time.time() else None


def from_request(headers: dict[str, str], subprotocols: list[str]) -> str:
    """Browsers cannot set headers on a WebSocket, so they send ["bearer", token] as subprotocols."""
    scheme, _, value = headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer":
        return value.strip()
    if len(subprotocols) == 2 and subprotocols[0] == "bearer":
        return subprotocols[1]
    return ""
