"""Dependency container and FastAPI state helpers for dispatch-api."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request, WebSocket

from app.config import Settings
from app.services.allocator import AmbulanceAllocator
from app.services.eta import ETACalculator
from app.services.geo_token import GeoTokenService
from app.services.locks import LockAndTokenStore
from app.services.repository import DispatchRepository
from app.services.ws_hub import DispatchWebSocketHub


@dataclass
class DispatchContainer:
    """Shared runtime services attached to FastAPI app.state."""

    settings: Settings
    repo: DispatchRepository
    locks: LockAndTokenStore
    eta: ETACalculator
    ws_hub: DispatchWebSocketHub
    geo_tokens: GeoTokenService
    allocator: AmbulanceAllocator


def get_container(request: Request) -> DispatchContainer:
    return request.app.state.container


def get_ws_container(websocket: WebSocket) -> DispatchContainer:
    return websocket.app.state.container
