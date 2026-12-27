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
    public_base_url: str = ""
    voice_orchestrator_url: str = ""
    maps_api_key: str = ""
    osrm_base_url: str = ""
    dispatch_host: str = "127.0.0.1"
    dispatch_port: int = 8081
    auth_secret: str = ""
    service_key: str = ""

    # Allocation & failover parameters (Section 9.1)
    search_radius_meters: float = 20000.0
    max_candidates: int = 5
    max_dispatch_attempts: int = 3
    offer_timeout_seconds: float = 30.0
    # Demo mode for when nobody is on the driver side: accept each offer after this many seconds. 0 turns it off.
    auto_accept_seconds: float = 0.0
    retry_window_seconds: float = 600.0  # keep looking for a driver this long
    retry_every_seconds: float = 10.0
    geocoder_url: str = "https://nominatim.openstreetmap.org"
    ambulance_lock_ttl_seconds: int = 20
    heartbeat_stale_seconds: float = 30.0
    geo_token_ttl_seconds: int = 1800  # 30 minutes

    @property
    def postgres_configured(self) -> bool:
        return bool(self.database_url)

    @property
    def redis_configured(self) -> bool:
        return bool(self.redis_url)

    def require_runtime(self) -> None:
        """Refuse to start when a service dispatch depends on is not configured."""
        required = {
            "DATABASE_URL": self.database_url,
            "REDIS_URL": self.redis_url,
            "PUBLIC_BASE_URL": self.public_base_url,
            "VOICE_ORCHESTRATOR_URL": self.voice_orchestrator_url,
            "OSRM_BASE_URL or MAPS_API_KEY": self.osrm_base_url or self.maps_api_key,
        }
        missing = [name for name, value in required.items() if not value.strip()]
        missing += [
            f"{name} (32 characters or more)"
            for name, value in (("AUTH_SECRET", self.auth_secret), ("SERVICE_KEY", self.service_key))
            if len(value) < 32
        ]
        if missing:
            raise RuntimeError(f"Missing required settings in .env: {', '.join(missing)}")

    @classmethod
    def from_env(cls, env_path: Path | None = None) -> "Settings":
        if env_path is None:
            for candidate in [
                Path.cwd() / ".env",
                *(folder / ".env" for folder in Path(__file__).resolve().parents[2:4]),
            ]:
                if candidate.exists():
                    env_path = candidate
                    break
        if env_path is not None:
            _load_dotenv(env_path)

        return cls(
            auth_secret=os.getenv("AUTH_SECRET", ""),
            service_key=os.getenv("SERVICE_KEY", ""),
            database_url=os.getenv("DATABASE_URL", ""),
            redis_url=os.getenv("REDIS_URL", ""),
            public_base_url=os.getenv("PUBLIC_BASE_URL", ""),
            voice_orchestrator_url=os.getenv("VOICE_ORCHESTRATOR_URL", ""),
            maps_api_key=os.getenv("MAPS_API_KEY", ""),
            osrm_base_url=os.getenv("OSRM_BASE_URL", ""),
            dispatch_host=os.getenv("DISPATCH_HOST", "127.0.0.1"),
            dispatch_port=int(os.getenv("DISPATCH_PORT", "8081")),
            search_radius_meters=float(os.getenv("DISPATCH_SEARCH_RADIUS_METERS", "20000")),
            max_candidates=int(os.getenv("DISPATCH_MAX_CANDIDATES", "5")),
            max_dispatch_attempts=int(os.getenv("DISPATCH_MAX_ATTEMPTS", "3")),
            auto_accept_seconds=float(os.getenv("DISPATCH_AUTO_ACCEPT_SECONDS", "0")),
            geocoder_url=os.getenv("GEOCODER_URL", "https://nominatim.openstreetmap.org"),
            offer_timeout_seconds=float(os.getenv("DISPATCH_OFFER_TIMEOUT_SECONDS", "30.0")),
            ambulance_lock_ttl_seconds=int(os.getenv("DISPATCH_LOCK_TTL_SECONDS", "20")),
            heartbeat_stale_seconds=float(os.getenv("HEARTBEAT_STALE_SECONDS", "30.0")),
            geo_token_ttl_seconds=int(os.getenv("GEO_TOKEN_TTL_SECONDS", "1800")),
        )
