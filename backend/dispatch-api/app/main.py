"""FastAPI Core Dispatch & Medical API application."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import Settings
from app.dependencies import DispatchContainer
from app.routes import driver, incidents, location, ws
from app.services.allocator import AmbulanceAllocator
from app.services.eta import ETACalculator
from app.services.geo_token import GeoTokenService
from app.services.locks import InMemoryLockAndTokenStore, LockAndTokenStore, build_lock_store
from app.services.repository import DispatchRepository, InMemoryDispatchRepository, build_repository
from app.services.ws_hub import DispatchWebSocketHub


def create_app(
    settings: Settings | None = None,
    repo: DispatchRepository | None = None,
    locks: LockAndTokenStore | None = None,
    eta: ETACalculator | None = None,
    ws_hub: DispatchWebSocketHub | None = None,
) -> FastAPI:
    """Create and configure the Core Dispatch & Medical API FastAPI server."""
    resolved_settings = settings or Settings.from_env()

    initial_repo = repo or InMemoryDispatchRepository(seed_demo=resolved_settings.seed_demo_fleet)
    initial_locks = locks or InMemoryLockAndTokenStore()
    initial_eta = eta or ETACalculator(resolved_settings)
    initial_hub = ws_hub or DispatchWebSocketHub()
    initial_geo = GeoTokenService(resolved_settings, initial_locks)
    initial_alloc = AmbulanceAllocator(
        settings=resolved_settings,
        repo=initial_repo,
        locks=initial_locks,
        eta=initial_eta,
        ws_hub=initial_hub,
    )

    container = DispatchContainer(
        settings=resolved_settings,
        repo=initial_repo,
        locks=initial_locks,
        eta=initial_eta,
        ws_hub=initial_hub,
        geo_tokens=initial_geo,
        allocator=initial_alloc,
    )

    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI):
        # Connect to PostgreSQL / Redis when configured (keeping safe in-memory fallback)
        if repo is None and resolved_settings.postgres_configured:
            container.repo = await build_repository(
                resolved_settings.database_url, seed_demo=resolved_settings.seed_demo_fleet
            )
            container.allocator.repo = container.repo
        if locks is None and resolved_settings.redis_configured:
            container.locks = await build_lock_store(resolved_settings.redis_url)
            container.geo_tokens.store = container.locks
            container.allocator.locks = container.locks
        try:
            yield
        finally:
            await container.allocator.aclose()
            await container.eta.aclose()
            await container.locks.aclose()
            await container.repo.aclose()

    fastapi_app = FastAPI(
        title="Emergency Medical Dispatch & Ambulance Allocation API",
        version="0.1.0",
        lifespan=lifespan,
    )
    fastapi_app.state.container = container

    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    fastapi_app.include_router(incidents.router)
    fastapi_app.include_router(location.router)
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

    return fastapi_app


app = create_app()
