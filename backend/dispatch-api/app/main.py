"""FastAPI Core Dispatch & Medical API application."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.auth import AuthMiddleware
from app.config import Settings
from app.dependencies import DispatchContainer
from app.routes import auth, driver, incidents, location, ws
from app.services.allocator import AmbulanceAllocator
from app.services.eta import ETACalculator
from app.services.geo_token import GeoTokenService
from app.services.locks import LockAndTokenStore, build_lock_store
from app.services.repository import DispatchRepository, build_repository
from app.services.ws_hub import DispatchWebSocketHub

_HERE = Path(__file__).resolve()
DRIVER_WEB_DIR = Path(
    os.getenv("DRIVER_WEB_DIR") or _HERE.parents[min(3, len(_HERE.parents) - 1)] / "frontend" / "driver-web"
)


def create_app(
    settings: Settings | None = None,
    repo: DispatchRepository | None = None,
    locks: LockAndTokenStore | None = None,
    eta: ETACalculator | None = None,
    ws_hub: DispatchWebSocketHub | None = None,
) -> FastAPI:
    """Create and configure the Core Dispatch & Medical API FastAPI server."""
    resolved_settings = settings or Settings.from_env()
    hub = ws_hub or DispatchWebSocketHub()
    router_eta = eta or ETACalculator(resolved_settings)
    allocator = AmbulanceAllocator(
        settings=resolved_settings, repo=repo, locks=locks, eta=router_eta, ws_hub=hub
    )
    container = DispatchContainer(
        settings=resolved_settings,
        repo=repo,
        locks=locks,
        eta=router_eta,
        ws_hub=hub,
        geo_tokens=GeoTokenService(resolved_settings, locks),
        allocator=allocator,
    )

    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI):
        if repo is None or locks is None:
            resolved_settings.require_runtime()
        if repo is None:
            container.repo = allocator.repo = await build_repository(resolved_settings.database_url)
        if locks is None:
            connected = await build_lock_store(resolved_settings.redis_url)
            container.locks = container.geo_tokens.store = allocator.locks = connected
        try:
            yield
        finally:
            await allocator.aclose()
            await container.eta.aclose()
            await container.locks.aclose()
            await container.repo.aclose()

    fastapi_app = FastAPI(
        title="Emergency Medical Dispatch & Ambulance Allocation API",
        version="0.1.0",
        lifespan=lifespan,
    )
    fastapi_app.state.container = container

    fastapi_app.add_middleware(AuthMiddleware)
    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    fastapi_app.include_router(incidents.router)
    fastapi_app.include_router(location.router)
    fastapi_app.include_router(auth.router)
    fastapi_app.include_router(driver.router)
    fastapi_app.include_router(ws.router)

    @fastapi_app.get("/health")
    async def health() -> dict[str, Any]:
        c: DispatchContainer = fastapi_app.state.container
        hospitals = await c.repo.list_hospitals()
        ambulances = await c.repo.list_ambulances()
        active_incidents = await c.repo.list_incidents()
        return {
            "status": "ok",
            "storage": type(c.repo).__name__,
            "locks": type(c.locks).__name__,
            "hospitals": len(hospitals),
            "ambulances": len(ambulances),
            "available_ambulances": sum(1 for a in ambulances if a.status.value == "AVAILABLE"),
            "incidents": len(active_incidents),
        }

    fastapi_app.mount("/driver", StaticFiles(directory=DRIVER_WEB_DIR, html=True), name="driver-web")
    return fastapi_app


app = create_app()
