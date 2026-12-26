"""Turn the place a caller names into a map position, only when the match really is that place.

Uses OpenStreetMap Nominatim. Its public server allows about one request a second; point GEOCODER_URL at your
own instance for real traffic.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass

import httpx

# Search this far around the hospital, in degrees (about 40 km).
_REACH = 0.38
_NEARBY = 0.022  # a landmark must be within about 2 km of the named area
_SAME = 0.006    # matches closer than this are the same spot
_FILLER = {"near", "the", "to", "at", "in", "opposite", "behind", "next", "side", "area", "close", "by"}
# Words that say what kind of thing it is, not which one.
_KINDS = {"bridge", "bus", "stand", "stop", "signal", "road", "street", "junction", "temple", "school",
          "hospital", "park", "station", "flyover", "market", "theatre", "church", "mosque", "college"}
_AREA_TYPES = {"city", "town", "suburb", "village", "neighbourhood", "quarter", "hamlet", "locality", "residential"}


class GeocodeError(RuntimeError):
    """The place search service did not answer."""


@dataclass(frozen=True)
class Place:
    lat: float
    lng: float
    name: str
    precise: bool  # False when only the surrounding area was found


class Geocoder:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    async def _search(self, query: str, lat: float, lng: float, reach: float) -> list[dict]:
        await asyncio.sleep(1.1)  # the public server allows about one request a second
        box = f"{lng - reach},{lat + reach},{lng + reach},{lat - reach}"
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                resp = await client.get(
                    f"{self.base_url}/search",
                    params={"q": query, "format": "jsonv2", "limit": 10, "viewbox": box, "bounded": 1},
                    headers={"User-Agent": "emergency-dispatch-prototype/0.1"},
                )
            resp.raise_for_status()
            return resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise GeocodeError(f"place search failed: {type(exc).__name__}") from exc

    async def _find(self, text: str, lat: float, lng: float, reach: float, area_only: bool = False) -> Place | None:
        """One place inside the box whose name contains what was said. Several far-apart matches count as none."""
        words = [w for w in re.split(r"[\s,.]+", text.lower()) if w and w not in _FILLER]
        distinct = [w for w in words if w not in _KINDS]
        if not distinct:
            return None

        def named(result: dict, needed: list[str]) -> bool:
            name = str(result.get("name") or "").lower()
            return all(word in name for word in needed)

        def only(results: list[dict], precise: bool) -> Place | None:
            if not results:
                return None
            first = results[0]
            lat0, lng0 = float(first["lat"]), float(first["lon"])
            if any(abs(float(r["lat"]) - lat0) > _SAME or abs(float(r["lon"]) - lng0) > _SAME for r in results):
                return None  # "Murugan temple" exists all over the city; guessing sends help to the wrong one
            return Place(lat0, lng0, first["name"], precise)

        def is_area(result: dict) -> bool:
            return (result.get("addresstype") or result.get("type")) in _AREA_TYPES

        def same_name(result: dict, wanted: list[str]) -> bool:
            """An area must be called what was said: "Madurai veerar street" is not "Madurai"."""
            got = [w for w in re.split(r"[\s,.]+", str(result.get("name") or "").lower())
                   if w and w != "zone" and not w.isdigit()]
            return len(got) == len(wanted) and all(g.startswith(w) for g, w in zip(got, wanted))

        results = await self._search(" ".join(words), lat, lng, reach)
        exact = [r for r in results if named(r, words) and (not is_area(r) or same_name(r, words))]
        if area_only:
            exact = [r for r in exact if same_name(r, words)]  # some localities are not tagged as areas
        if exact:
            areas = [r for r in exact if is_area(r)]
            return only(areas[:1] or exact, True)
        results = await self._search(" ".join(distinct), lat, lng, reach)
        return only([r for r in results if is_area(r) and same_name(r, distinct)][:1], False)

    async def locate(self, landmark: str, area: str, lat: float, lng: float) -> Place | None:
        """Find the area first and look for the landmark only near it."""
        around = await self._find(area, lat, lng, _REACH, area_only=True) if area.strip() else None
        if around is None:
            return await self._find(landmark, lat, lng, _REACH) if landmark.strip() else None
        if landmark.strip():
            exact = await self._find(landmark, around.lat, around.lng, _NEARBY)
            if exact and exact.precise:
                return exact
        return Place(around.lat, around.lng, around.name, False)
