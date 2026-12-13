"""Road distance & ETA estimation (OSRM / Google Distance Matrix with Haversine fallback)."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ETAResult:
    distance_meters: float
    eta_seconds: int
    provider: str = "haversine_road_factor"


def haversine_meters(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance between two WGS-84 points in meters."""
    earth_radius_m = 6_371_000.0
    d_lat = math.radians(lat2 - lat1)
    d_lng = math.radians(lng2 - lng1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(d_lng / 2) ** 2
    )
    return 2.0 * earth_radius_m * math.asin(min(1.0, math.sqrt(a)))


class ETACalculator:
    """Computes driving ETA for candidate ambulances using OSRM/Google Maps or road-adjusted Haversine."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(2.5, connect=1.0))
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()

    @staticmethod
    def fallback_eta(orig_lat: float, orig_lng: float, dest_lat: float, dest_lng: float) -> ETAResult:
        straight_m = haversine_meters(orig_lat, orig_lng, dest_lat, dest_lng)
        road_m = straight_m * 1.28  # Urban Indian road detour factor
        avg_speed_mps = 9.2  # ~33 km/h emergency urban average
        eta_s = max(90, int(round(road_m / avg_speed_mps)))
        return ETAResult(distance_meters=round(road_m, 1), eta_seconds=eta_s)

    async def estimate_eta(
        self,
        orig_lat: float,
        orig_lng: float,
        dest_lat: float,
        dest_lng: float,
    ) -> ETAResult:
        if self.settings.osrm_base_url:
            try:
                base = self.settings.osrm_base_url.rstrip("/")
                url = f"{base}/route/v1/driving/{orig_lng},{orig_lat};{dest_lng},{dest_lat}?overview=false"
                resp = await self._get_client().get(url)
                resp.raise_for_status()
                routes = resp.json().get("routes") or []
                if routes:
                    return ETAResult(
                        distance_meters=float(routes[0]["distance"]),
                        eta_seconds=max(60, int(round(float(routes[0]["duration"])))),
                        provider="osrm",
                    )
            except Exception as exc:
                logger.debug("OSRM ETA fallback triggered: %s", exc)

        if self.settings.maps_api_key:
            try:
                resp = await self._get_client().get(
                    "https://maps.googleapis.com/maps/api/distancematrix/json",
                    params={
                        "origins": f"{orig_lat},{orig_lng}",
                        "destinations": f"{dest_lat},{dest_lng}",
                        "mode": "driving",
                        "key": self.settings.maps_api_key,
                    },
                )
                resp.raise_for_status()
                rows = resp.json().get("rows") or []
                elem = rows[0]["elements"][0] if rows and rows[0].get("elements") else {}
                if elem.get("status") == "OK":
                    return ETAResult(
                        distance_meters=float(elem["distance"]["value"]),
                        eta_seconds=max(60, int(elem["duration"]["value"])),
                        provider="google_distance_matrix",
                    )
            except Exception as exc:
                logger.debug("Google Distance Matrix fallback triggered: %s", exc)

        return self.fallback_eta(orig_lat, orig_lng, dest_lat, dest_lng)
