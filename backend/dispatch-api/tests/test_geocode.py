"""Which search results are trusted enough to send an ambulance to."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.geocode import Geocoder


def result(name: str, lat: float, lng: float, kind: str = "place_of_worship") -> dict:
    return {"name": name, "lat": str(lat), "lon": str(lng), "type": kind}


class TestGeocoder(unittest.IsolatedAsyncioTestCase):
    def geocoder(self, *answers: list) -> Geocoder:
        geo = Geocoder("http://search")
        geo._search = AsyncMock(side_effect=list(answers))
        return geo

    async def test_a_name_found_in_several_places_is_not_guessed(self) -> None:
        temples = [result("Murugar Temple", 13.00, 80.20), result("Murugar Temple", 13.15, 80.10)]
        self.assertIsNone(await self.geocoder(temples).locate("Murugar temple", "", 13.08, 80.27))

    async def test_a_landmark_missing_near_the_area_gives_the_area(self) -> None:
        area = [result("Maduravoyal", 13.064, 80.167, "town")]
        place = await self.geocoder(area, [], []).locate("Murugar temple", "Maduravoyal", 13.08, 80.27)
        self.assertEqual((place.name, place.precise), ("Maduravoyal", False))

    async def test_another_bridge_is_not_accepted(self) -> None:
        porur = [result("Porur Bridge", 13.034, 80.149, "trunk")]
        area = [result("Maduravoyal", 13.064, 80.167, "town")]
        place = await self.geocoder(porur, area).locate("Maduravoyal bridge", "", 13.08, 80.27)
        self.assertEqual((place.name, place.precise), ("Maduravoyal", False))

    async def test_a_street_containing_the_name_is_not_the_area(self) -> None:
        street = [result("Madurai veerar street", 13.05, 80.21, "residential")]
        geo = self.geocoder(street, street, street, street, street, street)
        self.assertIsNone(await geo.locate("Madurai Bridge", "Madurai", 13.08, 80.27))

    async def test_best_guess_falls_back_to_overpass_then_the_whole_country(self) -> None:
        geo = self.geocoder([], [])
        geo._overpass = AsyncMock(return_value=None)
        geo._anywhere_in_india = AsyncMock(return_value="far away")
        self.assertEqual(await geo.best_guess("Murugar temple", "", 13.08, 80.27), "far away")
        geo._overpass.assert_awaited()
