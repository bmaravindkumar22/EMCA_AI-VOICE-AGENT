"""Road distance & ETA estimation (OSRM or Google Distance Matrix)."""

from __future__ import annotations

import math
from dataclasses import dataclass

import httpx

from app.config import Settings


class ETAError(RuntimeError):
    """The routing service did not return a driving time."""


@dataclass(frozen=True)
class ETAResult:
    distance_meters: float
    eta_seconds: int
    provider: str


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
    """Computes driving ETA for candidate ambulances using OSRM or Google Maps."""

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

    async def estimate_eta(
        self,
        orig_lat: float,
        orig_lng: float,
        dest_lat: float,
        dest_lng: float,
    ) -> ETAResult:
        """Road ETA, retried once because one dropped connection should not force manual dispatch."""
        try:
            return await self._request_eta(orig_lat, orig_lng, dest_lat, dest_lng)
        except ETAError:
            return await self._request_eta(orig_lat, orig_lng, dest_lat, dest_lng)

    async def _request_eta(
        self,
        orig_lat: float,
        orig_lng: float,
        dest_lat: float,
        dest_lng: float,
    ) -> ETAResult:
        """Road ETA from OSRM if OSRM_BASE_URL is set, otherwise Google. Raises ETAError."""
        try:
            if self.settings.osrm_base_url:
                base = self.settings.osrm_base_url.rstrip("/")
                url = f"{base}/route/v1/driving/{orig_lng},{orig_lat};{dest_lng},{dest_lat}?overview=false"
                resp = await self._get_client().get(url)
                resp.raise_for_status()
                route = resp.json()["routes"][0]
                return ETAResult(float(route["distance"]), max(60, round(float(route["duration"]))), "osrm")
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
            elem = resp.json()["rows"][0]["elements"][0]
            return ETAResult(
                float(elem["distance"]["value"]), max(60, int(elem["duration"]["value"])), "google_distance_matrix"
            )
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            # The exception text can include the API key, so report only its type.
            raise ETAError(f"routing service failed: {type(exc).__name__}") from exc
