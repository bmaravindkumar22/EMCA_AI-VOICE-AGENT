"""Configuration for the Core Dispatch & Medical API."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(dotenv_path: Path) -> None:
    if not dotenv_path.exists():
        return
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class Settings:
    """Runtime settings for database, Redis, maps ETA, and dispatch failover."""

    database_url: str = ""
    redis_url: str = ""
    public_base_url: str = "http://localhost:8080"
    voice_orchestrator_url: str = ""
    maps_api_key: str = ""
    osrm_base_url: str = ""
    dispatch_host: str = "127.0.0.1"
    dispatch_port: int = 8081

    # Allocation & failover parameters (Section 9.1)
    search_radius_meters: float = 20000.0
    max_candidates: int = 5
    max_dispatch_attempts: int = 3
    offer_timeout_seconds: float = 15.0
    ambulance_lock_ttl_seconds: int = 20
    heartbeat_stale_seconds: float = 30.0
    geo_token_ttl_seconds: int = 1800  # 30 minutes
    seed_demo_fleet: bool = True

    @property
    def postgres_configured(self) -> bool:
        return bool(self.database_url)

    @property
    def redis_configured(self) -> bool:
        return bool(self.redis_url)

    @classmethod
    def from_env(cls, env_path: Path | None = None) -> "Settings":
        if env_path is None:
            for candidate in [
                Path.cwd() / ".env",
                Path(__file__).resolve().parents[3] / ".env",
            ]:
                if candidate.exists():
                    env_path = candidate
                    break
        if env_path is not None:
            _load_dotenv(env_path)

        return cls(
            database_url=os.getenv("DATABASE_URL", ""),
            redis_url=os.getenv("REDIS_URL", ""),
            public_base_url=os.getenv("PUBLIC_BASE_URL", "http://localhost:8080"),
            voice_orchestrator_url=os.getenv("VOICE_ORCHESTRATOR_URL", ""),
            maps_api_key=os.getenv("MAPS_API_KEY", ""),
            osrm_base_url=os.getenv("OSRM_BASE_URL", ""),
            dispatch_host=os.getenv("DISPATCH_HOST", "127.0.0.1"),
            dispatch_port=int(os.getenv("DISPATCH_PORT", "8081")),
            search_radius_meters=float(os.getenv("DISPATCH_SEARCH_RADIUS_METERS", "20000")),
            max_candidates=int(os.getenv("DISPATCH_MAX_CANDIDATES", "5")),
            max_dispatch_attempts=int(os.getenv("DISPATCH_MAX_ATTEMPTS", "3")),
            offer_timeout_seconds=float(os.getenv("DISPATCH_OFFER_TIMEOUT_SECONDS", "15.0")),
            ambulance_lock_ttl_seconds=int(os.getenv("DISPATCH_LOCK_TTL_SECONDS", "20")),
            heartbeat_stale_seconds=float(os.getenv("HEARTBEAT_STALE_SECONDS", "30.0")),
            geo_token_ttl_seconds=int(os.getenv("GEO_TOKEN_TTL_SECONDS", "1800")),
            seed_demo_fleet=os.getenv("SEED_DEMO_FLEET", "true").lower() in {"1", "true", "yes"},
        )
